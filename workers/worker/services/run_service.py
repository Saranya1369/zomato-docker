"""Scraping run completion and notification management."""

from ..db import connection, one
from ..repository import now, bump
from ..notifications import notify_run_completed


def finish_run_if_done(run_id):
    with connection() as conn:
        with conn.cursor() as cur:
            active = one(cur, "SELECT COUNT(*) AS n FROM scraper_job WHERE run_id=%s AND status IN ('queued','running')", (run_id,))
            if active["n"]: return
            run = one(cur, "SELECT * FROM scraper_scraperun WHERE id=%s FOR UPDATE", (run_id,))
            if not run or run["status"] not in ("processing", "completed"): return
            if run["jobs_done"] + run["jobs_failed"] < run["processing_target"]: return
            should_notify = run["status"] != "completed"
            err = f"{run['jobs_failed']} restaurant job(s) failed after retries." if run["jobs_failed"] else run["error"]
            cur.execute("UPDATE scraper_scraperun SET status='completed', finished_at=%s, error=%s WHERE id=%s", (now(), err, run_id))
            run["status"] = "completed"; run["finished_at"] = now(); run["error"] = err
    if should_notify: notify_run_completed(run)


def finish_restaurant_job(run_id, **counters):
    if counters.get("reviews_failed"):
        bump(run_id, jobs_failed=1, **counters)
    else:
        bump(run_id, jobs_done=1, **counters)
    finish_run_if_done(run_id)
