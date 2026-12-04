"""Celery entry point. This module imports no Django code."""
from redis import Redis
from .celery_app import app
from .config import CELERY_BROKER_URL, QUEUE_NAME
from .services import execute_db_job


@app.task(bind=True, name="worker.tasks.execute_job", max_retries=None)
def execute_job(self, job_id):
    # Serialize duplicate deliveries and recovery against the same database job.
    lock = Redis.from_url(CELERY_BROKER_URL).lock(
        f"{QUEUE_NAME}:execute:{job_id}", timeout=3660, blocking=False,
    )
    if not lock.acquire():
        raise self.retry(countdown=30)
    try:
        from .db import connection
        # Holding the execution lease means a prior Celery execution is gone.
        # Recover its DB claim before the normal queued-only claim runs.
        with connection() as conn:
            with conn.cursor() as cur:
                cur.execute("""
                    UPDATE scraper_job j SET status='queued', worker='', started_at=NULL
                    FROM scraper_scraperun r
                    WHERE j.id=%s AND j.run_id=r.id AND j.status='running'
                      AND r.cancel_requested=FALSE
                      AND r.status = 'processing'
                """, (job_id,))
        return execute_db_job(job_id, worker_name=self.request.hostname)
    finally:
        lock.release()
