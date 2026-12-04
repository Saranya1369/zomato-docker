"""Republish outstanding DB jobs to Celery for lease-protected recovery."""
from .models import Job, ScrapeRun
from .services import enqueue_job


def requeue_orphaned_jobs():
    # Do not reset running rows here: only the worker holding the execution
    # lease may recover a claim, so live workers cannot race recovery.
    jobs = Job.objects.filter(
        status=Job.RUNNING, run__cancel_requested=False,
        run__status__in=ScrapeRun.ACTIVE_STATUSES,
    )
    count = 0
    for job in jobs:
        enqueue_job(job, strict=True)
        count += 1
    return count


requeue_orphaned_web_jobs = requeue_orphaned_jobs


def enqueue_pending_jobs():
    for job in Job.objects.filter(
        status=Job.QUEUED, run__cancel_requested=False,
        run__status__in=ScrapeRun.ACTIVE_STATUSES,
    ).order_by("id"):
        enqueue_job(job)
