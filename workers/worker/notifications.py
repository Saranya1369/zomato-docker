import requests
from .config import SLACK_WEBHOOK_URL, SLACK_TIMEOUT

def notify_run_completed(run):
    if not SLACK_WEBHOOK_URL:
        print("[SLACK] Webhook not configured; skipping notification", flush=True)
        return False
    city = run.get("city") or run.get("city_requested") or "Unknown city"
    message = (
        f"Zomato scraping completed for {city} (run #{run['id']})\n"
        f"Restaurants processed: {run.get('jobs_done', 0) + run.get('jobs_failed', 0)}\n"
        f"Jobs failed: {run.get('jobs_failed', 0)}\n"
        f"Reviews saved: {run.get('reviews_saved', 0)} "
        f"(complete: {run.get('reviews_completed', 0)}, none: {run.get('reviews_no_reviews', 0)}, "
        f"partial: {run.get('reviews_partial', 0)})"
    )
    try:
        response = requests.post(SLACK_WEBHOOK_URL, json={"text": message}, timeout=SLACK_TIMEOUT)
        response.raise_for_status()
        print("[SLACK] Completion notification sent", flush=True)
        return True
    except requests.RequestException as exc:
        print(f"[SLACK] Notification failed: {type(exc).__name__}", flush=True)
        return False
