"""PostgreSQL queries and persistence operations for workers."""

from datetime import datetime, timezone

from .db import connection, one


def now(): return datetime.now(timezone.utc)


def fetch_job(job_id):
    with connection() as conn:
        with conn.cursor() as cur:
            return one(cur, "SELECT * FROM scraper_job WHERE id=%s", (job_id,))


def fetch_run(run_id):
    with connection() as conn:
        with conn.cursor() as cur:
            return one(cur, "SELECT * FROM scraper_scraperun WHERE id=%s", (run_id,))


def fetch_restaurant(restaurant_id):
    with connection() as conn:
        with conn.cursor() as cur:
            return one(cur, "SELECT * FROM scraper_restaurant WHERE id=%s", (restaurant_id,))


def update_job(job_id, **fields):
    if not fields: return
    cols = list(fields)
    sql = "UPDATE scraper_job SET " + ",".join(f'"{c}"=%s' for c in cols) + " WHERE id=%s"
    with connection() as conn:
        with conn.cursor() as cur: cur.execute(sql, [fields[c] for c in cols] + [job_id])


def update_failed_review(review_id, **fields):
    if not fields: return
    fields["updated_at"] = now()
    cols = list(fields)
    sql = "UPDATE scraper_reviewsfailed SET " + ",".join(f'"{c}"=%s' for c in cols) + " WHERE id=%s"
    with connection() as conn:
        with conn.cursor() as cur: cur.execute(sql, [fields[c] for c in cols] + [review_id])


def pending_failed_review(job):
    restaurant = fetch_restaurant(job["restaurant_id"])
    if not restaurant or not restaurant.get("restaurant_uuid"):
        return None, None
    # A restaurant can be reused by a newer run. Attribute this attempt's
    # saved reviews to the job's run, not the restaurant's latest request.
    restaurant["request_id"] = fetch_run(job["run_id"])["run_uuid"]
    with connection() as conn:
        with conn.cursor() as cur:
            row = one(cur, """
                SELECT * FROM scraper_reviewsfailed
                WHERE restaurant_uuid = %s AND job_id = %s AND status = 'queued'
                ORDER BY page_number
                LIMIT 1
            """, (restaurant["restaurant_uuid"], job["id"]))
    return restaurant, row


def update_run(run_id, **fields):
    if not fields: return
    cols = list(fields)
    sql = "UPDATE scraper_scraperun SET " + ",".join(f'"{c}"=%s' for c in cols) + " WHERE id=%s"
    with connection() as conn:
        with conn.cursor() as cur: cur.execute(sql, [fields[c] for c in cols] + [run_id])


def bump(run_id, **counters):
    if not counters: return
    sets = ",".join(f'"{k}"="{k}"+%s' for k in counters)
    with connection() as conn:
        with conn.cursor() as cur: cur.execute(f"UPDATE scraper_scraperun SET {sets} WHERE id=%s", list(counters.values())+[run_id])


def is_cancelled(run_id):
    with connection() as conn:
        with conn.cursor() as cur:
            row = one(cur, "SELECT cancel_requested FROM scraper_scraperun WHERE id=%s", (run_id,))
            return not row or row["cancel_requested"]


def set_stage(job_id, stage): update_job(job_id, stage=str(stage)[:200])


def create_location(cur, name):
    row = one(cur, "INSERT INTO scraper_location (id,name,created_at) VALUES (gen_random_uuid(),%s,%s) RETURNING id", (name, now()))
    return row["id"]


def save_review_page(restaurant, page, items, total_reviews, next_page, advance_checkpoint=True):
    with connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id FROM scraper_restaurant WHERE id=%s FOR UPDATE",
                (restaurant["id"],),
            )

            before = one(cur, """
                SELECT COUNT(*) AS n
                FROM scraper_review
                WHERE restaurant_id=%s AND request_id=%s
            """, (restaurant["id"], restaurant["request_id"]))["n"]

            for position, (review_id, text) in enumerate(items):
                rid = str(review_id or f"page-{page}-position-{position}")
                cur.execute("""INSERT INTO scraper_review (restaurant_id,restaurant_uuid,request_id,review_id,review_text,page,position)
                VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (restaurant_id,review_id) DO UPDATE SET review_text=EXCLUDED.review_text,page=EXCLUDED.page,position=EXCLUDED.position,restaurant_uuid=EXCLUDED.restaurant_uuid,request_id=EXCLUDED.request_id""",
                (restaurant["id"], restaurant["restaurant_uuid"], restaurant["request_id"], rid, (text or "").strip() or "no text", int(page), position))
            if advance_checkpoint:
                cur.execute("UPDATE scraper_restaurant SET total_reviews=%s,reviews_count=%s,next_review_page=GREATEST(next_review_page,%s),review_status='in_progress',updated_at=%s WHERE id=%s", (int(total_reviews or 0), str(int(total_reviews or 0)), int(next_page), now(), restaurant["id"]))
            else:
                cur.execute("UPDATE scraper_restaurant SET total_reviews=%s,reviews_count=%s,updated_at=%s WHERE id=%s", (int(total_reviews or 0), str(int(total_reviews or 0)), now(), restaurant["id"]))
            row = one(cur, "SELECT COUNT(*) AS n FROM scraper_review WHERE restaurant_id=%s", (restaurant["id"],))
            after = one(cur, """
                SELECT COUNT(*) AS n
                FROM scraper_review
                WHERE restaurant_id=%s AND request_id=%s
            """, (restaurant["id"], restaurant["request_id"]))["n"]

            added = max(0, after - before)

            if added and restaurant["request_id"]:
                cur.execute("""
                    UPDATE scraper_scraperun
                    SET reviews_saved = reviews_saved + %s
                    WHERE run_uuid = %s
                """, (added, restaurant["request_id"]))

            return row["n"]


def update_restaurant(restaurant_pk, **fields):
    if not fields: return
    cols=list(fields)
    sql="UPDATE scraper_restaurant SET "+",".join(f'"{c}"=%s' for c in cols)+",updated_at=%s WHERE id=%s"
    with connection() as conn:
        with conn.cursor() as cur: cur.execute(sql,[fields[c] for c in cols]+[now(),restaurant_pk])


def has_saved_data(restaurant_id):
    """Match Django's Restaurant.has_saved_data property."""
    with connection() as conn:
        with conn.cursor() as cur:
            row = one(cur, """
                SELECT
                    r.details_saved AND (
                        EXISTS (
                            SELECT 1 FROM scraper_review v
                            WHERE v.restaurant_id = r.id
                        )
                        OR (
                            r.review_status = 'complete'
                            AND r.total_reviews = 0
                        )
                    ) AS valid
                FROM scraper_restaurant r
                WHERE r.id = %s
            """, (restaurant_id,))
            return bool(row and row["valid"])
