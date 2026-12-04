"""Django run management and Celery job dispatch through Redis."""

import threading

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from .models import FailedRestaurant, Job, Location, Restaurant, Review, ReviewsFailed, ScrapeRun
from .notifications import notify_run_completed

def log(message):
    print(f"[{threading.current_thread().name}] {message}", flush=True)


def cancel_run(run):
    with transaction.atomic():
        ScrapeRun.objects.filter(pk=run.pk, status__in=ScrapeRun.ACTIVE_STATUSES).update(
            cancel_requested=True, status=ScrapeRun.CANCELLED, finished_at=timezone.now(),
        )
        queued_ids = list(run.jobs.filter(status=Job.QUEUED).values_list("id", flat=True))
        run.jobs.filter(status__in=(Job.PENDING, Job.QUEUED)).update(
            status=Job.CANCELLED, finished_at=timezone.now()
        )
        cancelled_restaurant_jobs = run.jobs.filter(
            kind=Job.RESTAURANT, status=Job.CANCELLED,
        )
        restaurant_ids = list(
            cancelled_restaurant_jobs.exclude(restaurant__isnull=True)
            .values_list("restaurant_id", flat=True).distinct()
        )
        cancelled_restaurant_jobs.delete()
        if restaurant_ids:
            Restaurant.objects.filter(pk__in=restaurant_ids, jobs__isnull=True).delete()
    for job_id in queued_ids:
        cancel_celery_job(job_id)


def reconcile_stale_runs():
    """Close active runs whose jobs are all finished (e.g. workers were stopped)."""
    for run in ScrapeRun.objects.filter(status__in=ScrapeRun.ACTIVE_STATUSES):
        if run.jobs.filter(status__in=(Job.PENDING, Job.QUEUED, Job.RUNNING)).exists():
            continue
        with transaction.atomic():
            locked = ScrapeRun.objects.select_for_update().get(pk=run.pk)
            if locked.status not in ScrapeRun.ACTIVE_STATUSES:
                continue
            if locked.jobs.filter(status__in=(Job.PENDING, Job.QUEUED, Job.RUNNING)).exists():
                continue
            if locked.cancel_requested:
                locked.status = ScrapeRun.CANCELLED
                locked.finished_at = timezone.now()
                locked.save(update_fields=["status", "finished_at"])
                continue
            should_notify = locked.status != ScrapeRun.COMPLETED
            locked.status = ScrapeRun.COMPLETED
            locked.finished_at = timezone.now()
            locked.save(update_fields=["status", "finished_at"])
        if should_notify:
            notify_run_completed(locked)


def finish_run_if_done(run_id):
    """Mark a run completed once all jobs are finished; notify Slack once."""
    with transaction.atomic():
        run = ScrapeRun.objects.select_for_update().filter(pk=run_id).first()
        if not run or run.status not in (ScrapeRun.PROCESSING, ScrapeRun.COMPLETED):
            return False
        if run.jobs.filter(status__in=(Job.PENDING, Job.QUEUED, Job.RUNNING)).exists():
            return False
        if run.jobs_done + run.jobs_failed < run.processing_target:
            return False
        should_notify = run.status != ScrapeRun.COMPLETED
        error = f"{run.jobs_failed} restaurant job(s) awaiting manual retry." if run.jobs_failed else ""
        run.status = ScrapeRun.COMPLETED
        run.finished_at = timezone.now()
        run.error = error
        run.save(update_fields=["status", "finished_at", "error"])
    if should_notify:
        notify_run_completed(run)
    return True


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


def _celery_enabled():
    return getattr(settings, "CELERY_ENQUEUE", True)


def get_celery_app():
    from zomato_site.celery import app
    return app


def cancel_celery_job(job_id):
    # Database cancellation is authoritative, including delayed page tasks.
    if not _celery_enabled():
        return
    try:
        attempts = Job.objects.filter(pk=job_id).values_list("attempts", flat=True).first()
        get_celery_app().control.revoke(f"scrape-job-{job_id}-a{int(attempts or 0)}")
    except Exception as exc:
        log(f"[CELERY] Could not revoke job #{job_id}: {exc}")


def enqueue_job(job, when=None, strict=False):
    """Publish a DB job; strict callers roll back their transaction on failure."""
    if not _celery_enabled():
        return
    try:
        return get_celery_app().send_task(
            "worker.tasks.execute_job", args=[job.pk],
            task_id=f"scrape-job-{job.pk}-a{int(job.attempts or 0)}",
            queue=settings.CELERY_TASK_DEFAULT_QUEUE, eta=when or job.retry_at,
        )
    except Exception as exc:
        if strict:
            raise
        log(f"[CELERY] Could not enqueue job #{job.pk}: {exc}")


def restaurant_retry_candidates(run_id):
    return FailedRestaurant.objects.filter(
        run_id=run_id, kind=Job.RESTAURANT, status=Job.FAILED,
    ).exclude(failed_review_pages__status__in=(ReviewsFailed.FAILED, ReviewsFailed.QUEUED, ReviewsFailed.PENDING))


def retry_failures(run_id, restaurant_id=None):
    """Mark manual retries pending for Beat, including selected review pages."""
    if restaurant_id is None:
        ids = list(restaurant_retry_candidates(run_id).values_list("pk", flat=True))
    else:
        ids = list(Job.objects.filter(
            run_id=run_id, restaurant_id=restaurant_id, status=Job.FAILED,
            failed_review_pages__status=ReviewsFailed.FAILED,
        ).values_list("pk", flat=True).distinct())
    queued, errors = [], []
    for job_id in ids:
        try:
            with transaction.atomic():
                run = ScrapeRun.objects.select_for_update().get(pk=run_id)
                if run.cancel_requested:
                    raise ValueError("This run was cancelled; its failures cannot be retried.")
                job = Job.objects.select_for_update().get(pk=job_id, run_id=run_id)
                if job.status != Job.FAILED:
                    continue
                pages = job.failed_review_pages.filter(status=ReviewsFailed.FAILED)
                if restaurant_id is None and pages.exists():
                    continue
                if restaurant_id is not None and not pages.exists():
                    continue
                counters = job.payload.get("_result_counters", {})
                # Older jobs predate per-attempt accounting; infer their terminal failure.
                if not counters:
                    review_failure = restaurant_id is not None or job.restaurant.details_saved
                    counters = {"jobs_failed": 1, "reviews_failed" if review_failure else "details_failed": 1}
                    if restaurant_id is not None and job.restaurant.details_saved:
                        counters["details_passed"] = 1
                allowed = {"jobs_done", "jobs_failed", "details_passed", "details_failed", "reviews_completed",
                           "reviews_no_reviews", "reviews_partial", "reviews_failed", "reviews_cancelled"}
                for key, value in counters.items():
                    if key in allowed:
                        setattr(run, key, max(0, getattr(run, key) - int(value)))
                run.status = ScrapeRun.PROCESSING
                run.finished_at = None
                run.error = ""
                run.save()
                job.status = Job.PENDING
                job.retry_at = None
                job.started_at = job.finished_at = None
                job.worker = ""
                job.stage = "Manual review-page retry" if restaurant_id is not None else "Manual restaurant retry"
                job.save()
                if restaurant_id is not None:
                    pages.update(status=ReviewsFailed.QUEUED, updated_at=timezone.now())
                queued.append(job_id)
        except ValueError:
            raise
        except Exception as exc:
            log(f"[MANUAL RETRY] Job #{job_id}: {exc}")
            errors.append({"job_id": job_id, "error": "Could not enqueue job. Please try again."})
    result = {"queued": len(queued), "job_ids": queued, "errors": errors}
    if errors:
        result["error"] = f"Queued {len(queued)} job(s); {len(errors)} could not be queued. Please try again."
    return result
