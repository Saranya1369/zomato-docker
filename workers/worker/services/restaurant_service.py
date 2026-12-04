"""Restaurant details and review processing workflow."""

from .. import zomato_client as client
from ..worker_logging import log
from .review_service import review_restaurant

from ..repository import (
    fetch_restaurant,
    fetch_run,
    is_cancelled,
    set_stage,
    update_restaurant,
)


def process_restaurant(job):
    run_id=job["run_id"]; restaurant=fetch_restaurant(job["restaurant_id"]); item=job["payload"] or {}
    restaurant["request_id"] = fetch_run(run_id)["run_uuid"]
    name=restaurant["restaurant_name"] or restaurant["restaurant_url"]
    if is_cancelled(run_id): return {}
    session=None
    try:
        if (
            restaurant["details_saved"]
            and job["stage"] == "Recovered interrupted job"
        ):
            log(f"[RESUME] {name}: reusing saved details")
            session = client.create_session()

            item = dict(item)
            item["restaurant_id"] = restaurant["restaurant_id"]
            item["restaurant_url"] = restaurant["restaurant_url"]

            counters = review_restaurant(
                job, session, restaurant, item
            )
            counters["details_passed"] = 1
            return counters

        set_stage(job["id"],"Extracting restaurant details"); log(f"[START] {name}")
        try:
            session = client.create_session()
            details = client.restaurant_details(session, item)
        except Exception as exc:
            exc.scraper_counter = {"details_failed": 1}
            update_restaurant(restaurant["id"], review_status="failed")
            raise
        fields={k:details.get(k) or "" for k in ("address","postal_code","mobile_number","opening_hours")}
        fields["cuisine"]=details.get("cuisine") or item.get("cuisine","")
        fields["rating"]=details.get("rating") or item.get("rating","")
        if not restaurant["restaurant_id"]: fields["restaurant_id"]=details.get("restaurant_id") or ""
        if not restaurant["reviews_count"]: fields["reviews_count"]=item.get("reviews_count","")
        fields["details_saved"]=any(fields[k] for k in ("address","postal_code","mobile_number","opening_hours"))
        update_restaurant(restaurant["id"],**fields)
        if fields["details_saved"]: log(f"[DETAILS SAVED] {name}")
        else: log(f"[DETAILS EMPTY] {name}")
        counters=review_restaurant(job,session,restaurant,item)
        if fields["details_saved"]: counters["details_passed"]=1
        return counters
    finally:
        if session: session.close()
