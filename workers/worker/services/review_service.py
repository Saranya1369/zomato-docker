"""Review persistence and failed-page retry workflow."""

from .. import zomato_client as client
from ..db import connection, one
from ..worker_logging import log
from .run_service import finish_restaurant_job

from ..repository import (
    now,
    update_job,
    update_failed_review,
    update_restaurant,
    is_cancelled,
    set_stage,
    save_review_page,
)

FAILED_REVIEW_RETRIES = 3


def record_failed_review(job, restaurant, page, error):
    error_message = str(error)[:1000]
    with connection() as conn:
        with conn.cursor() as cur:
            row = one(cur, """
                INSERT INTO scraper_reviewsfailed
                    (restaurant_uuid, page_number, retry_count, status, error_message, created_at, updated_at, job_id)
                VALUES (%s, %s, 0, 'queued', %s, %s, %s, %s)
                ON CONFLICT (restaurant_uuid, page_number) DO UPDATE
                SET status = CASE WHEN scraper_reviewsfailed.retry_count >= 3 THEN 'failed' ELSE 'queued' END,
                    job_id = EXCLUDED.job_id,
                    error_message = EXCLUDED.error_message,
                    updated_at = EXCLUDED.updated_at
                RETURNING id, retry_count, status
            """, (
                restaurant["restaurant_uuid"], int(page), error_message, now(), now(), job["id"],
            ))
    if row["status"] == "failed":
        update_job(job["id"], status="failed", finished_at=now(), error=error_message)
        finish_restaurant_job(job["run_id"], reviews_failed=1)
        return row
    update_job(
        job["id"],
        status="queued",
        stage=f"Review page {page} queued for retry",
        error=error_message[:500],
        worker="",
        finished_at=None,
        retry_at=None,
    )
    from ..queue import enqueue_failed_review_page
    try:
        enqueue_failed_review_page(job["id"], row["id"], int(row["retry_count"] or 0))
    except Exception as exc:
        update_failed_review(row["id"], status="failed", error_message=f"Queue failed: {exc}")
        update_job(job["id"], status="failed", finished_at=now())
        finish_restaurant_job(job["run_id"], reviews_failed=1)
    return row


def review_restaurant(job, session, restaurant, item, start_page=None, already_saved_count=None):
    run_id = job["run_id"]
    name = restaurant["restaurant_name"] or restaurant["restaurant_url"]
    if is_cancelled(run_id):
        update_restaurant(restaurant["id"], review_status="cancelled"); return {"reviews_cancelled": 1}
    if already_saved_count is None:
        with connection() as conn:
            with conn.cursor() as cur: already = one(cur, "SELECT COUNT(*) AS n FROM scraper_review WHERE restaurant_id=%s", (restaurant["id"],))["n"]
    else:
        already = int(already_saved_count or 0)
    if restaurant["review_status"] == "complete":
        return {"reviews_completed": 1} if already else {"reviews_no_reviews": 1}
    retry_scheduled = [False]
    def on_page(page, items, total, next_page):
        saved = save_review_page(restaurant, page, items, total, next_page)
        log(f"[REVIEW PAGE] {name}: page={page} received={len(items)} saved_total={saved}")
        return saved
    def on_page_error(page, exc, status):
        retry_scheduled[0] = True
        update_restaurant(restaurant["id"], review_status="failed")
        record_failed_review(job, restaurant, page, f"{status}: {exc}")
        log(f"[REVIEW PAGE FAILED] {name}: page={page} queued for retry")
    try:
        _texts, total, status = client.extract_reviews(session, item, stop_check=lambda: is_cancelled(run_id), max_reviews=None,
            start_page=start_page if start_page is not None else max(2, int(restaurant.get("next_review_page") or 2)),
            already_saved_count=already, on_page=on_page, on_page_error=on_page_error,
            on_progress=lambda stage, page: set_stage(job["id"], f"{stage} (page {page})"))
    except Exception:
        update_restaurant(restaurant["id"], review_status="failed"); raise
    if retry_scheduled[0]:
        return {"review_page_retry_scheduled": 1}
    if status == "partial_401_403":
        update_restaurant(restaurant["id"], review_status="failed")
        raise PermissionError("Zomato rejected the session while fetching reviews. Refresh workers/worker/cookies.txt.")
    update_restaurant(restaurant["id"], review_status=status, total_reviews=int(total or 0))
    with connection() as conn:
        with conn.cursor() as cur: saved = one(cur, "SELECT COUNT(*) AS n FROM scraper_review WHERE restaurant_id=%s", (restaurant["id"],))["n"]
    counters = {}
    if status == "cancelled": counters["reviews_cancelled"] = 1
    elif status == "complete": counters["reviews_no_reviews" if saved == 0 and not total else "reviews_completed"] = 1
    else: counters["reviews_partial"] = 1
    log(f"[REVIEWS {status.upper()}] {name}: stored={saved} reported={total}")
    return counters


def retry_failed_review_page(job, restaurant, failed):
    page = int(failed["page_number"])
    attempt = int(failed["retry_count"] or 0) + 1
    name = restaurant["restaurant_name"] or restaurant["restaurant_url"]
    if is_cancelled(job["run_id"]):
        update_failed_review(failed["id"], status="failed", error_message="Run cancelled")
        return {"reviews_cancelled": 1}
    if attempt > FAILED_REVIEW_RETRIES:
        update_failed_review(failed["id"], status="failed")
        update_restaurant(restaurant["id"], review_status="failed")
        update_job(
            job["id"], status="failed", stage="",
            finished_at=now(), retry_at=None,
            error="Review page retry budget exhausted",
        )
        return {"reviews_failed": 1}
    set_stage(job["id"], f"Retrying review page {page} ({attempt}/{FAILED_REVIEW_RETRIES})")
    update_failed_review(failed["id"], retry_count=attempt)
    session = None
    try:
        session = client.create_session()
        item = dict(job["payload"] or {})
        item.update(restaurant_url=restaurant["restaurant_url"], restaurant_id=restaurant["restaurant_id"])
        items, next_page, page_total = client.fetch_review_page(session, item, page)
        total_reviews = page_total or int(restaurant.get("total_reviews") or 0)
        with connection() as conn:
            with conn.cursor() as cur:
                already = one(cur, "SELECT COUNT(*) AS n FROM scraper_review WHERE restaurant_id=%s", (restaurant["id"],))["n"]
        if not items and total_reviews > already:
            raise ValueError(f"Review page {page} returned no reviews while reviews remain missing")
        saved = save_review_page(restaurant, page, items, total_reviews, next_page)
        update_failed_review(failed["id"], retry_count=attempt, status="completed", error_message="")
        complete = bool(total_reviews and saved >= total_reviews)
        update_restaurant(restaurant["id"], review_status="complete" if complete else "partial")
        log(f"[REVIEW PAGE RETRY] {name}: page={page} succeeded on retry {attempt}")
        return {"reviews_completed" if complete else "reviews_partial": 1}
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
        if attempt < FAILED_REVIEW_RETRIES:
            update_failed_review(
                failed["id"], retry_count=attempt, status="queued", error_message=error,
            )
            from ..queue import enqueue_failed_review_page
            update_job(
                job["id"], status="queued", worker="", finished_at=None, retry_at=None,
                stage=f"Review page {page} retry {attempt}/{FAILED_REVIEW_RETRIES} failed",
                error=error[:500],
            )
            try:
                enqueue_failed_review_page(job["id"], failed["id"], attempt)
            except Exception as enqueue_exc:
                update_failed_review(
                    failed["id"], status="failed", error_message=f"Queue failed: {enqueue_exc}",
                )
                update_restaurant(restaurant["id"], review_status="failed")
                update_job(
                    job["id"], status="failed", stage="",
                    finished_at=now(), retry_at=None,
                    error=f"Queue failed: {enqueue_exc}"[:500],
                )
                return {"reviews_failed": 1}
            log(f"[REVIEW PAGE RETRY] {name}: page={page} failed on retry {attempt}, queued again")
            return {"review_page_retry_queued": 1}
        update_failed_review(
            failed["id"], retry_count=attempt, status="failed", error_message=error,
        )
        update_restaurant(restaurant["id"], review_status="failed")
        update_job(
            job["id"], status="failed", stage="", finished_at=now(), retry_at=None,
            error=error[:500],
        )
        log(f"[REVIEW PAGE FAILED] {name}: page={page} failed after {attempt} retries")
        return {"reviews_failed": 1}
    finally:
        if session:
            session.close()
