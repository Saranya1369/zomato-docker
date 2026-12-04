"""Zomato scraping pipeline using psycopg + Celery/Redis only.

This module intentionally has no Django dependency. It talks to the same
PostgreSQL tables created by the Django backend's migrations.
"""
from datetime import timedelta
from .. import zomato_client as client
from .. import zomato_http as http
from .. import zomato_discovery as discovery
from .. import zomato_reviews as reviews
from ..config import CLIENT_SETTINGS, JOB_RETRIES, JOB_RETRY_DELAY
from ..db import connection, one
from ..worker_logging import log, threading_name
from .discovery_service import discover_city
from .restaurant_service import process_restaurant

from .review_service import (
    record_failed_review,
    review_restaurant,
    retry_failed_review_page,
)

from .run_service import (
    finish_restaurant_job,
    notify_backend_completion,
)

from ..repository import (
    now,
    fetch_job,
    fetch_run,
    fetch_restaurant,
    has_saved_data,
    update_job,
    update_failed_review,
    pending_failed_review,
    update_run,
    bump,
    is_cancelled,
    set_stage,
    create_location,
    save_review_page,
    update_restaurant,
)



for key, value in CLIENT_SETTINGS.items():
    setattr(client, key, value)
    if hasattr(http, key):
        setattr(http, key, value)
    if hasattr(discovery, key):
        setattr(discovery, key, value)
    if hasattr(reviews, key):
        setattr(reviews, key, value)

client.MAX_REVIEW_PAGES = 0
reviews.MAX_REVIEW_PAGES = 0


def execute_db_job(job_id, worker_name=None):
    worker_name=worker_name or threading_name()
    with connection() as conn:
        with conn.cursor() as cur:
            job=one(cur,"SELECT * FROM scraper_job WHERE id=%s AND status='queued' AND (retry_at IS NULL OR retry_at <= %s) FOR UPDATE",(job_id,now()))
            if not job: return False
            cur.execute("UPDATE scraper_job SET status='running',worker=%s,started_at=%s WHERE id=%s",(worker_name,now(),job_id))
    job=fetch_job(job_id); run_id=job["run_id"]
    try:
        restaurant, failed_review = None, None
        if job["kind"]=="restaurant":
            restaurant, failed_review = pending_failed_review(job)
        if failed_review:
            # One claimed restaurant job serializes all explicitly selected pages.
            any_failed = False
            counters = {}
            while failed_review:
                counters = retry_failed_review_page(job, restaurant, failed_review) or {}
                any_failed = any_failed or bool(counters.get("reviews_failed"))
                restaurant, failed_review = pending_failed_review(job)
            with connection() as conn:
                with conn.cursor() as cur:
                    remaining = one(cur, "SELECT COUNT(*) AS n FROM scraper_reviewsfailed WHERE job_id=%s AND status != 'completed'", (job_id,))["n"]
            if any_failed or remaining:
                counters = {"reviews_failed": 1}
                update_restaurant(job["restaurant_id"], review_status="failed")
            if restaurant["details_saved"]:
                counters["details_passed"] = 1
            failed_review = True
        elif job["kind"]=="discover": discover_city(job); counters={}
        else: counters=process_restaurant(job) or {}
        if (
            job["kind"] == "restaurant"
            and not failed_review
            and not counters.get("reviews_cancelled")
            and not counters.get("reviews_failed")
            and not is_cancelled(run_id)
            and not has_saved_data(job["restaurant_id"])
        ):
            exc = RuntimeError(
                "No usable details or reviews were saved"
            )
            exc.scraper_counter = {"reviews_failed": 1}
            raise exc

        if counters.get("reviews_failed"):
            finish_restaurant_job(run_id, job_id=job_id, **counters)
            return False

        if job["kind"]=="restaurant": finish_restaurant_job(run_id,job_id=job_id,**counters)
        else:
            update_job(job_id,status="done",stage="",finished_at=now(),retry_at=None,error="")
            notify_backend_completion(run_id)
        return True
    except Exception as exc:
        current=fetch_job(job_id); attempts=int(current["attempts"] or 0)+1
        error=f"{type(exc).__name__}: {exc}"
        failure_counters = getattr(
            exc, "scraper_counter", {"reviews_failed": 1}
        )
        if job["kind"] == "discover" and attempts<=JOB_RETRIES:
            retry_at=now()+timedelta(seconds=JOB_RETRY_DELAY)
            update_job(job_id,status="queued",attempts=attempts,stage=f"Retry {attempts}/{JOB_RETRIES} in {JOB_RETRY_DELAY:g}s",error=error,worker="",finished_at=None,retry_at=retry_at)
            from ..queue import enqueue_job_id
            try:
                enqueue_job_id(job_id, delay=JOB_RETRY_DELAY)
            except Exception as enqueue_exc:
                log(f"[QUEUE] Could not enqueue retry #{job_id}: {enqueue_exc}")
                update_job(job_id,status="failed",attempts=attempts,stage="",finished_at=now(),retry_at=None,error=error)
                if job["kind"]=="restaurant":
                    bump(run_id, jobs_failed=1, **failure_counters)
                    notify_backend_completion(run_id)
                else: update_run(run_id,status="failed",error=error,finished_at=now())
                return False
            log(f"[JOB RETRY] #{job_id}: {error}")
            return False
        if job["kind"]=="restaurant":
            with connection() as conn:
                with conn.cursor() as cur:
                    cur.execute("UPDATE scraper_reviewsfailed SET status='failed', error_message=%s, updated_at=%s WHERE job_id=%s AND status='queued'",
                                (error, now(), job_id))
            finish_restaurant_job(run_id, job_id=job_id, job_fields={"error": error}, **failure_counters)
        else:
            update_job(job_id,status="failed",attempts=attempts,stage="",finished_at=now(),retry_at=None,error=error)
            update_run(run_id,status="failed",error=error,finished_at=now())
        log(f"[JOB FAILED] #{job_id}: {error}")
        return False
