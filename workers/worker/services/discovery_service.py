"""City discovery and restaurant job creation."""

import json

from .. import zomato_client as client
from ..db import connection, one
from ..worker_logging import log
from ..repository import (
    now,
    fetch_run,
    is_cancelled,
    update_run,
    set_stage,
    create_location,
)


def discover_city(job):
    run = fetch_run(job["run_id"])
    run_id = run["id"]
    if is_cancelled(run_id): return
    update_run(run_id, status="discovering")
    session = None
    try:
        set_stage(job["id"], "Resolving city")
        session = client.create_session()
        city = client.resolve_city(session, run["city_requested"])
        city_name = city["city_name"]
        location_name = city.get("requested_display_title") or city.get("display_title") or city_name
        with connection() as conn:
            with conn.cursor() as cur: location_id = create_location(cur, location_name)
        update_run(run_id, city=city_name, location_id=location_id)
        log(f"[DISCOVERY] {run['city_requested']!r} resolved to {location_name}")
        set_stage(job["id"], "Reading search context")
        state = client.initial_search_context(session, city)
        seen_urls = set()
        progress = [state["page"]]
        def report(count, total, page):
            progress[0] = int(page or 0)
            set_stage(job["id"], f"Discovering: page {page}, {count} found")
            update_run(run_id, discovered=int(count), api_reported_total=int(total or 0), discovery_page=progress[0])
        def queue_item(item):
            url = item.get("restaurant_url")
            if not url or url in seen_urls or is_cancelled(run_id): return
            seen_urls.add(url)
            new_job_id = None
            with connection() as conn:
                with conn.cursor() as cur:
                    rest = one(cur, """INSERT INTO scraper_restaurant
                    (location_id,request_id,restaurant_uuid,city,restaurant_url,restaurant_id,restaurant_name,address,postal_code,mobile_number,opening_hours,cuisine,rating,reviews_count,details_saved,review_status,next_review_page,total_reviews,updated_at)
                    VALUES (%s,%s,gen_random_uuid(),%s,%s,%s,%s,'','','','','',%s,%s,FALSE,'pending',2,0,%s)
                    ON CONFLICT(restaurant_url) DO UPDATE SET location_id=EXCLUDED.location_id,request_id=EXCLUDED.request_id,city=EXCLUDED.city,restaurant_id=EXCLUDED.restaurant_id,restaurant_name=EXCLUDED.restaurant_name,rating=EXCLUDED.rating,reviews_count=EXCLUDED.reviews_count,updated_at=EXCLUDED.updated_at
                    RETURNING id""", (location_id, run["run_uuid"], city_name, url, item.get("restaurant_id", ""), item.get("restaurant_name", ""), item.get("rating", ""), item.get("reviews_count", ""), now()))
                    inserted = one(cur, """INSERT INTO scraper_job (run_id,kind,restaurant_id,payload,status,attempts,stage,worker,error,created_at)
                    VALUES (%s,'restaurant',%s,%s::jsonb,'queued',0,'','','',%s)
                    ON CONFLICT (run_id,restaurant_id) WHERE restaurant_id IS NOT NULL DO NOTHING RETURNING id""", (run_id, rest["id"], json.dumps(item), now()))
                    if inserted:
                        new_job_id = inserted["id"]
                        cur.execute("UPDATE scraper_scraperun SET processing_target=processing_target+1,status='processing' WHERE id=%s", (run_id,))
            # Enqueue only after the PostgreSQL transaction commits so another
            # worker cannot race an uncommitted Job row.
            if new_job_id:
                from ..queue import enqueue_job_id
                try:
                    enqueue_job_id(new_job_id)
                except Exception as exc:
                    log(f"[QUEUE] Could not enqueue job #{new_job_id}: {exc}")
            report(len(seen_urls), state["total"], progress[0])
        restaurants, reported_total = client.discover_restaurants(
            session, city, state["search_id"], state["page"], state["offset"], state["shown"], state["total"],
            search_metadata=state["search_metadata"], stop_check=lambda: is_cancelled(run_id),
            progress_callback=report, on_new_restaurant=queue_item)
    except Exception as exc:
        update_run(run_id, status="failed", error=f"{type(exc).__name__}: {exc}", finished_at=now())
        raise
    finally:
        if session: session.close()
    if is_cancelled(run_id): return

    for item in restaurants or []:
        queue_item(item)
    if is_cancelled(run_id): return

    with connection() as conn:
        with conn.cursor() as cur:
            row = one(cur, "SELECT COUNT(*) AS n FROM scraper_job WHERE run_id=%s AND kind='restaurant'", (run_id,))
    queued = row["n"]
    if not queued:
        update_run(run_id, status="no_restaurants_found", discovered=len(seen_urls), api_reported_total=int(reported_total or 0), discovery_page=progress[0], processing_target=0, finished_at=now())
        return
    update_run(run_id, status="processing", discovered=len(seen_urls), api_reported_total=int(reported_total or 0), discovery_page=progress[0], processing_target=queued)
    log(f"[DISCOVERY DONE] {city_name}: {len(seen_urls)} URLs found, {queued} jobs queued")
