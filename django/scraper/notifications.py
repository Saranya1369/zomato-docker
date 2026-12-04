"""Slack notifications for completed scraping runs."""
import requests
from django.conf import settings

SLACK_WEBHOOK_URL = getattr(settings, "SLACK_WEBHOOK_URL", "")
SLACK_TIMEOUT = float(getattr(settings, "SLACK_WEBHOOK_TIMEOUT", 5))


def notify_run_completed(run):
    if not SLACK_WEBHOOK_URL:
        print("[SLACK] Webhook not configured; skipping notification", flush=True)
        return False
    city = run.city or run.city_requested or "Unknown city"
    message = (
        f"Zomato scraping completed for {city} (run #{run.pk})\n"
        f"Restaurants processed: {run.jobs_done + run.jobs_failed}\n"
        f"Jobs failed: {run.jobs_failed}\n"
        f"Reviews saved: {run.reviews_saved} "
        f"(complete: {run.reviews_completed}, none: {run.reviews_no_reviews}, "
        f"partial: {run.reviews_partial})"
    )
    try:
        response = requests.post(SLACK_WEBHOOK_URL, json={"text": message}, timeout=SLACK_TIMEOUT)
        response.raise_for_status()
        print("[SLACK] Completion notification sent", flush=True)
        return True
    except requests.RequestException as exc:
        print(f"[SLACK] Notification failed: {type(exc).__name__}", flush=True)
        return False
