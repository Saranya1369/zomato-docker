"""Redis/RQ dispatch helpers shared by the standalone worker package."""
from datetime import timedelta
from redis import Redis
from rq import Queue
from rq.exceptions import DuplicateJobError, NoSuchJobError
from rq.job import Job as RQJob, JobStatus
from .config import REDIS_URL, QUEUE_NAME

def get_queue():
    return Queue(QUEUE_NAME, connection=Redis.from_url(REDIS_URL), default_timeout=3600)

def _reuse_or_clear(queue, job_id):
    try:
        existing = RQJob.fetch(job_id, connection=queue.connection)
    except NoSuchJobError:
        return None
    if existing.get_status() in (JobStatus.QUEUED, JobStatus.SCHEDULED, JobStatus.STARTED):
        return existing
    existing.delete()
    return None

def _enqueue_task(queue, job_id, delay, options):
    def submit():
        if delay and delay > 0:
            return queue.enqueue_in(
                timedelta(seconds=delay), "worker.tasks.execute_job", job_id,
                unique=True, **options,
            )
        return queue.enqueue(
            "worker.tasks.execute_job", job_id, unique=True, **options,
        )

    existing = _reuse_or_clear(queue, options["job_id"])
    if existing is not None:
        return existing
    try:
        return submit()
    except DuplicateJobError:
        existing = _reuse_or_clear(queue, options["job_id"])
        return existing if existing is not None else submit()

def enqueue_job_id(job_id, delay=0):
    queue=get_queue()
    from .db import connection, one
    with connection() as conn:
        with conn.cursor() as cur:
            row=one(cur, "SELECT attempts FROM scraper_job WHERE id=%s", (job_id,))
    attempt=int(row["attempts"] or 0) if row else 0
    options={"job_id":f"scrape-job-{job_id}-a{attempt}","job_timeout":3600,"result_ttl":86400,"failure_ttl":86400*7}
    return _enqueue_task(queue, job_id, delay, options)

def enqueue_failed_review_page(job_id, failed_review_id, retry_count, delay=0):
    queue=get_queue()
    rq_job_id=f"scrape-job-{job_id}-page-{failed_review_id}-r{retry_count}"
    options={"job_id":rq_job_id,"job_timeout":3600,"result_ttl":86400,"failure_ttl":86400*7}
    return _enqueue_task(queue, job_id, delay, options)


def recover_interrupted_jobs():
    """Recover abandoned jobs before starting a standalone worker."""
    from rq import Worker
    from .db import connection

    queue = get_queue()

    with queue.connection.lock(
        f"{QUEUE_NAME}:startup-recovery",
        timeout=300,
        blocking_timeout=30,
    ):
        if Worker.all(connection=queue.connection):
            print(
                "[RECOVERY] Existing workers registered; "
                "automatic recovery skipped",
                flush=True,
            )
            return 0

        with connection() as conn:
            with conn.cursor() as cur:
                cur.execute("""
                    SELECT j.id, j.attempts
                    FROM scraper_job j
                    JOIN scraper_scraperun r ON r.id = j.run_id
                    WHERE j.status = 'running'
                      AND r.cancel_requested = FALSE
                      AND r.status IN ('queued', 'discovering', 'processing')
                    ORDER BY j.id
                    FOR UPDATE OF j
                """)
                jobs = cur.fetchall()

                for job in jobs:
                    rq_id = (
                        f"scrape-job-{job['id']}"
                        f"-a{job['attempts'] or 0}"
                    )

                    try:
                        old_job = RQJob.fetch(
                            rq_id,
                            connection=queue.connection,
                        )
                    except NoSuchJobError:
                        old_job = None

                    if old_job is not None:
                        if old_job.get_status() == JobStatus.STARTED:
                            print(
                                f"[RECOVERY] Job #{job['id']} "
                                "still STARTED in Redis; skipped",
                                flush=True,
                            )
                            continue

                        old_job.delete()

                    cur.execute("""
                        UPDATE scraper_job
                        SET status = 'queued',
                            worker = '',
                            stage = 'Recovered interrupted job',
                            started_at = NULL,
                            finished_at = NULL,
                            retry_at = NULL
                        WHERE id = %s
                    """, (job["id"],))

        # Include previously recovered jobs if dispatch was interrupted.
        with connection() as conn:
            with conn.cursor() as cur:
                cur.execute("""
                    SELECT j.id, j.attempts
                    FROM scraper_job j
                    JOIN scraper_scraperun r ON r.id = j.run_id
                    WHERE j.status = 'queued'
                      AND j.stage = 'Recovered interrupted job'
                      AND r.cancel_requested = FALSE
                      AND r.status IN ('queued', 'discovering', 'processing')
                    ORDER BY j.id DESC
                """)
                recovered = cur.fetchall()

        count = 0

        for job in recovered:
            rq_id = (
                f"scrape-job-{job['id']}"
                f"-a{job['attempts'] or 0}"
            )

            existing = _reuse_or_clear(queue, rq_id)

            if existing is None:
                queue.enqueue(
                    "worker.tasks.execute_job",
                    job["id"],
                    job_id=rq_id,
                    job_timeout=3600,
                    result_ttl=86400,
                    failure_ttl=86400 * 7,
                    at_front=True,
                    unique=True,
                )

            print(
                f"[RECOVERY] Requeued job #{job['id']}",
                flush=True,
            )
            count += 1

        return count
