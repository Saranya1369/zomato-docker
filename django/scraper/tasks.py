"""Django-side Celery tasks: restaurant dispatch + run completion.

The scraping worker consumes only `worker.tasks.execute_job` on the scraping
queue; these tasks run on a separate backend consumer.
"""
from django.conf import settings
from django.db import connection, transaction
from redis import Redis

from zomato_site.celery import app

from .services import finish_run_if_done

DISPATCH_LOCK_TTL = 3660
DISPATCH_CYCLE_SECONDS = 5
MAX_BATCH = 10


def _scraping_queue():
    return settings.CELERY_TASK_DEFAULT_QUEUE


def _enqueue_scraping_task(job_id, task_id, delay=0):
    return app.send_task(
        "worker.tasks.execute_job", args=[job_id], task_id=task_id,
        queue=_scraping_queue(), countdown=max(0, delay or 0),
    )


def dispatch_pending_restaurants(batch_size=10):
    """Publish at most ten pending restaurant jobs globally, oldest first.

    Hold each row lock through publication and commit so execution cannot race
    the status change. A failed publish rolls back that job to pending.
    """
    dispatched = 0
    for _ in range(max(0, min(MAX_BATCH, int(batch_size)))):
        with transaction.atomic():
            with connection.cursor() as cur:
                cur.execute(
                    """
                    SELECT j.id, j.attempts FROM scraper_job j
                    JOIN scraper_scraperun r ON r.id=j.run_id
                    WHERE j.kind='restaurant' AND j.status='pending'
                      AND (j.retry_at IS NULL OR j.retry_at <= NOW())
                      AND r.cancel_requested=FALSE
                      AND r.status IN ('discovering', 'processing')
                    ORDER BY j.id LIMIT 1 FOR UPDATE OF j SKIP LOCKED
                    """
                )
                row = cur.fetchone()
                if not row:
                    break
                job_id, attempts = row
                cur.execute("UPDATE scraper_job SET status='queued' WHERE id=%s", (job_id,))
                _enqueue_scraping_task(job_id, f"scrape-job-{job_id}-a{attempts or 0}")
        dispatched += 1
    return dispatched


@app.task(name="scraper.tasks.dispatch_restaurant_jobs", ignore_result=True)
def dispatch_restaurant_jobs(batch_size=10):
    """Serialize dispatchers and discard catch-up ticks rather than bursting."""
    queue = _scraping_queue()
    redis = Redis.from_url(settings.CELERY_BROKER_URL)
    lock = redis.lock(f"{queue}:dispatch-lock", timeout=DISPATCH_LOCK_TTL, blocking=False)
    if not lock.acquire():
        return 0
    try:
        if not redis.set(f"{queue}:dispatch-cycle", "1", nx=True, ex=DISPATCH_CYCLE_SECONDS):
            return 0
        return dispatch_pending_restaurants(batch_size)
    finally:
        lock.release()


@app.task(name="scraper.tasks.run_completion", ignore_result=True, acks_late=True)
def run_completion(run_id):
    """Mark a run completed + notify Slack once all its jobs are finished."""
    return finish_run_if_done(run_id)
