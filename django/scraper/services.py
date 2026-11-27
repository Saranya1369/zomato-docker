"""Django run management and Redis/RQ job dispatch."""

import threading

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from .models import Job, Location, Restaurant, Review, ScrapeRun

def log(message):
    print(f"[{threading.current_thread().name}] {message}", flush=True)


def cancel_run(run):
    with transaction.atomic():
        ScrapeRun.objects.filter(pk=run.pk, status__in=ScrapeRun.ACTIVE_STATUSES).update(
            cancel_requested=True, status=ScrapeRun.CANCELLED, finished_at=timezone.now(),
        )
        queued_ids = list(run.jobs.filter(status=Job.QUEUED).values_list("id", flat=True))
        run.jobs.filter(status=Job.QUEUED).update(
            status=Job.CANCELLED, finished_at=timezone.now()
        )
    for job_id in queued_ids:
        cancel_rq_job(job_id)


def reconcile_stale_runs():
    """Close active runs whose jobs are all finished (e.g. workers were stopped)."""
    for run in ScrapeRun.objects.filter(status__in=ScrapeRun.ACTIVE_STATUSES):
        if run.jobs.filter(status__in=(Job.QUEUED, Job.RUNNING)).exists():
            continue
        ScrapeRun.objects.filter(
            pk=run.pk, status__in=ScrapeRun.ACTIVE_STATUSES
        ).update(
            status=ScrapeRun.CANCELLED if run.cancel_requested else ScrapeRun.COMPLETED,
            finished_at=timezone.now(),
        )


def reset_city_for_fresh_run(city_query):
    """Clear stored reviews and checkpoints so a rerun starts from page 2."""
    name = (city_query or "").strip()
    if not name:
        return 0

    names = {name}
    names.update(
        ScrapeRun.objects.filter(city_requested__iexact=name)
        .exclude(city="")
        .values_list("city", flat=True)
    )
    names.update(Location.objects.filter(name__iexact=name).values_list("name", flat=True))

    scope = Q(city__in=names) | Q(location__name__in=names)
    restaurants = Restaurant.objects.filter(scope)
    Review.objects.filter(restaurant__in=restaurants).delete()
    return restaurants.update(
        review_status="pending",
        next_review_page=2,
        total_reviews=0,
        details_saved=False,
        reviews_count="",
    )


def start_run(city_query, fresh=True):
    """Cancel any active run, then queue URL discovery for a new city."""
    for active in ScrapeRun.objects.filter(status__in=ScrapeRun.ACTIVE_STATUSES):
        cancel_run(active)

    with transaction.atomic():
        if fresh:
            reset_city_for_fresh_run(city_query)
        run = ScrapeRun.objects.create(city_requested=city_query.strip())
        job = Job.objects.create(run=run, kind=Job.DISCOVER)
    enqueue_job(job)
    return run


def _rq_enabled():
    return getattr(settings, "RQ_ENQUEUE", True)


def get_queue():
    import django_rq
    return django_rq.get_queue("default")


def cancel_rq_job(job_id):
    if not _rq_enabled():
        return
    try:
        from rq.exceptions import NoSuchJobError
        from rq.job import Job as RQJob
        from rq.registry import ScheduledJobRegistry, StartedJobRegistry

        queue = get_queue()
        job_ids = set(queue.get_job_ids())
        job_ids.update(StartedJobRegistry(queue=queue).get_job_ids())
        job_ids.update(ScheduledJobRegistry(queue=queue).get_job_ids())
        for rq_job_id in job_ids:
            try:
                rq_job = RQJob.fetch(rq_job_id, connection=queue.connection)
            except NoSuchJobError:
                continue
            if (
                rq_job.func_name == "worker.tasks.execute_job"
                and rq_job.args
                and str(rq_job.args[0]) == str(job_id)
            ):
                rq_job.cancel()
    except Exception as exc:
        log(f"[RQ] Could not cancel job #{job_id}: {exc}")


def enqueue_job(job, when=None):
    """Enqueue a DB Job to Redis/RQ. No-op when disabled or Redis unavailable."""
    if not _rq_enabled():
        return
    try:
        from rq.exceptions import DuplicateJobError, NoSuchJobError
        from rq.job import Job as RQJob, JobStatus

        queue = get_queue()
        options = {
            "job_id": f"scrape-job-{job.pk}-a{int(job.attempts or 0)}",
            "job_timeout": 3600,
            "result_ttl": 86400,
            "failure_ttl": 86400 * 7,
        }

        def reuse_or_clear():
            try:
                existing = RQJob.fetch(options["job_id"], connection=queue.connection)
            except NoSuchJobError:
                return None
            if existing.get_status() in (JobStatus.QUEUED, JobStatus.SCHEDULED, JobStatus.STARTED):
                return existing
            existing.delete()
            return None

        def submit():
            if when is None:
                return queue.enqueue(
                    "worker.tasks.execute_job", job.pk, unique=True, **options
                )
            return queue.enqueue_at(
                when, "worker.tasks.execute_job", job.pk, unique=True, **options
            )

        existing = reuse_or_clear()
        if existing is not None:
            return existing
        try:
            return submit()
        except DuplicateJobError:
            existing = reuse_or_clear()
            return existing if existing is not None else submit()
    except Exception as exc:
        log(f"[RQ] Could not enqueue job #{job.pk}: {exc}")

