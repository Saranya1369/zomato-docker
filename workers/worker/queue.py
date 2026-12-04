"""Celery dispatch helpers shared by the standalone worker package."""
from .celery_app import app
from .config import QUEUE_NAME


def _enqueue_task(job_id, task_id, delay=0):
    return app.send_task(
        "worker.tasks.execute_job", args=[job_id], task_id=task_id,
        queue=QUEUE_NAME, countdown=max(0, delay or 0),
    )


def enqueue_job_id(job_id, delay=0):
    from .db import connection, one
    with connection() as conn:
        with conn.cursor() as cur:
            row = one(cur, "SELECT attempts FROM scraper_job WHERE id=%s", (job_id,))
    attempt = int(row["attempts"] or 0) if row else 0
    return _enqueue_task(job_id, f"scrape-job-{job_id}-a{attempt}", delay)


def enqueue_failed_review_page(job_id, failed_review_id, retry_count, delay=0):
    return _enqueue_task(
        job_id, f"scrape-job-{job_id}-page-{failed_review_id}-r{retry_count}", delay,
    )


def recover_interrupted_jobs():
    """Recover discovery only; restaurant delivery uses Celery late ACKs.

    Pending restaurants are handled by backend Celery Beat. Republishing every
    outstanding restaurant here would bypass the batch limit and duplicate queued messages.
    """
    from .db import connection
    with connection() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT j.id, j.attempts, j.retry_at
                FROM scraper_job j JOIN scraper_scraperun r ON r.id=j.run_id
                WHERE j.status IN ('queued', 'running')
                  AND j.kind='discover'
                  AND r.cancel_requested=FALSE
                  AND r.status IN ('queued', 'discovering', 'processing')
                ORDER BY j.id
            """)
            jobs = cur.fetchall()
    for job in jobs:
        app.send_task(
            "worker.tasks.execute_job", args=[job["id"]],
            task_id=f"scrape-job-{job['id']}-a{job['attempts'] or 0}",
            queue=QUEUE_NAME, eta=job["retry_at"],
        )
    return len(jobs)
