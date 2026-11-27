"""Helpers for recovering scrape jobs from the Redis/RQ queue.

Jobs live in Postgres, while Redis/RQ dispatches them to `../workers/run_worker.sh`.
"""
import os


def _pid_alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _active_rq_worker_names():
    try:
        import django_rq
        from rq import Worker
        connection = django_rq.get_connection("default")
        return {worker.name for worker in Worker.all(connection=connection)}
    except Exception:
        return None


def requeue_orphaned_jobs():
    """Requeue DB jobs left 'running' by a stopped worker and re-enqueue to RQ."""
    from .models import Job
    from .services import enqueue_job

    active_names = _active_rq_worker_names()
    count = 0
    for job in Job.objects.filter(status=Job.RUNNING):
        worker = job.worker or ""
        alive = False
        if worker.startswith("web-"):
            try:
                alive = _pid_alive(int(worker.split("-")[1]))
            except (IndexError, ValueError):
                alive = False
        elif active_names is not None:
            alive = worker in active_names
        elif worker:
            alive = True
        if alive:
            continue
        job.status = Job.QUEUED
        job.worker = ""
        job.stage = ""
        job.started_at = None
        job.save(update_fields=["status", "worker", "stage", "started_at"])
        enqueue_job(job)
        count += 1
    return count


# Backwards-compatible alias
requeue_orphaned_web_jobs = requeue_orphaned_jobs


def enqueue_pending_jobs():
    """Enqueue any DB jobs still marked QUEUED (e.g. after Redis flush/restart)."""
    from .models import Job
    from .services import enqueue_job

    for job in Job.objects.filter(status=Job.QUEUED).order_by("id"):
        try:
            enqueue_job(job)
        except Exception:
            pass
