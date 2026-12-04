"""Scraping run job persistence + backend completion signal."""

from psycopg.types.json import Jsonb

from ..celery_app import app
from ..config import BACKEND_QUEUE
from ..db import connection, one
from ..repository import now
from ..worker_logging import log

RUN_COMPLETION_TASK = "scraper.tasks.run_completion"


def notify_backend_completion(run_id):
    """Ask Django to check run completion + notify; worker does no Slack."""
    try:
        app.send_task(RUN_COMPLETION_TASK, args=[run_id], queue=BACKEND_QUEUE)
    except Exception as exc:
        log(f"[COMPLETION] Could not signal backend for run #{run_id}: {exc}")


def finish_restaurant_job(run_id, job_id=None, job_fields=None, **counters):
    failed = counters.get("reviews_failed") or counters.get("details_failed")
    counters["jobs_failed" if failed else "jobs_done"] = 1
    with connection() as conn:
        with conn.cursor() as cur:
            # Match the retry endpoint's lock order and publish terminal status
            # together with counters, so a click cannot race result accounting.
            cur.execute("SELECT id FROM scraper_scraperun WHERE id=%s FOR UPDATE", (run_id,))
            if job_id is not None:
                fields = {"status": "failed" if failed else "done", "finished_at": now(),
                          "retry_at": None, "stage": "Awaiting manual retry" if failed else ""}
                if not failed:
                    fields["error"] = ""
                fields.update(job_fields or {})
                assignments = ",".join(f'"{key}"=%s' for key in fields)
                cur.execute(f"UPDATE scraper_job SET {assignments}, attempts=attempts+%s, payload=payload || %s WHERE id=%s",
                            list(fields.values()) + [int(bool(failed)), Jsonb({"_result_counters": counters}), job_id])
            sets = ",".join(f'"{key}"="{key}"+%s' for key in counters)
            cur.execute(f"UPDATE scraper_scraperun SET {sets} WHERE id=%s", list(counters.values()) + [run_id])
    notify_backend_completion(run_id)
