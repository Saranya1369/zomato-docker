"""PostgreSQL access for the scraper worker."""
from contextlib import contextmanager
import psycopg
from psycopg.rows import dict_row
from .config import DATABASE

@contextmanager
def connection():
    conn = psycopg.connect(**DATABASE, row_factory=dict_row)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

def one(cur, sql, params=()):
    cur.execute(sql, params)
    return cur.fetchone()

def execute(sql, params=()):
    with connection() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            return cur.rowcount
