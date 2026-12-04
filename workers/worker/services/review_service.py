"""Review persistence and failed-page retry workflow."""

from .. import zomato_client as client
from ..db import connection, one
from ..worker_logging import log

from ..repository import (
    now,
    update_job,
    update_failed_review,
    update_restaurant,
    is_cancelled,
    set_stage,
    save_review_page,
)

def record_failed_review(job, restaurant, page, error):
    error_message = str(error)[:1000]
    with connection() as conn:
        with conn.cursor() as cur:
            row = one(cur, """
                INSERT INTO scraper_reviewsfailed
                    (restaurant_uuid, page_number, retry_count, status, error_message, created_at, updated_at, job_id)
                VALUES (%s, %s, 0, 'failed', %s, %s, %s, %s)
                ON CONFLICT (job_id, page_number) DO UPDATE
                SET status = 'failed',
                    error_message = EXCLUDED.error_message,
                    updated_at = EXCLUDED.updated_at
                RETURNING id, retry_count, status
            """, (
                restaurant["restaurant_uuid"], int(page), error_message, now(), now(), job["id"],
            ))
    update_job(job["id"], error=error_message, stage="Review pages awaiting manual retry")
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
    page_failed = [False]
    def on_page(page, items, total, next_page):
        saved = save_review_page(restaurant, page, items, total, next_page)
        log(f"[REVIEW PAGE] {name}: page={page} received={len(items)} saved_total={saved}")
        return saved
    def on_page_error(page, exc, status):
        page_failed[0] = True
        update_restaurant(restaurant["id"], review_status="failed")
        record_failed_review(job, restaurant, page, f"{status}: {exc}")
        log(f"[REVIEW PAGE FAILED] {name}: page={page} awaiting manual retry")
    try:
        _texts, total, status = client.extract_reviews(session, item, stop_check=lambda: is_cancelled(run_id), max_reviews=None,
            start_page=start_page if start_page is not None else max(2, int(restaurant.get("next_review_page") or 2)),
            already_saved_count=already, on_page=on_page, on_page_error=on_page_error,
            on_progress=lambda stage, page: set_stage(job["id"], f"{stage} (page {page})"))
    except Exception:
        update_restaurant(restaurant["id"], review_status="failed"); raise
    if page_failed[0]:
        return {"reviews_failed": 1}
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
    set_stage(job["id"], f"Manually retrying review page {page} (attempt {attempt})")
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
        update_failed_review(
            failed["id"], retry_count=attempt, status="failed", error_message=error,
        )
        update_restaurant(restaurant["id"], review_status="failed")
        update_job(
            job["id"],
            error=error[:500],
        )
        log(f"[REVIEW PAGE FAILED] {name}: page={page} failed after {attempt} retries")
        return {"reviews_failed": 1}
    finally:
        if session:
            session.close()
