#Zomato Worker

This is an independent Python/Celery worker. It does **not** import Django, load Django settings, use Django ORM, or run migrations. It connects directly to the same PostgreSQL tables used by the Django backend and consumes tasks from the Redis `scraping` queue.

## Setup

1. Copy `.env.example` to `.env` and set the same PostgreSQL and Redis values used by `django/`.
2. Configure authorized session credentials in `worker/cookies.txt`. Do not commit it.
3. Ensure PostgreSQL migrations have already been applied by the Django backend.
4. Start Redis and PostgreSQL.
5. Run `./run_worker.sh` from this folder. It starts the **scraping worker only**; pending-job dispatch, Celery Beat, run completion, and Slack notifications live in the Django backend (see `django/scraper/tasks.py`).

The Django backend enqueues city discovery immediately. The worker runs `discover_city` and saves restaurant jobs as `pending` in PostgreSQL. **Django Celery Beat** triggers the backend dispatcher every five seconds to publish at most ten pending restaurant jobs globally, oldest first, to the `scraping` queue. It publishes smaller batches immediately and skips empty cycles. Discovery can continue while earlier restaurants are being dispatched and scraped.

## Start scheduling and monitoring

Apply migration `0015_pending_dispatch` from Django before starting the updated processes. From `workers/`:

```bash
# Starts scraping (default concurrency 3)
./run_worker.sh

# Optional, in another terminal: Flower at http://localhost:5555
.venv/bin/celery -A worker.celery_app:app flower --address=127.0.0.1 --port=5555
```

Keep the launcher terminal open. Ctrl+C gracefully shuts down the scraper. If the scraper exits, the launcher stops. A local lock prevents launching a second stack from this folder.

**Django side** must also run `celery -A zomato_site worker -Q backend,dispatcher` and `celery -A zomato_site beat`. Backend Beat schedules `scraper.tasks.dispatch_restaurant_jobs` (every 5s, batch 10, `dispatcher` queue); backend sends scraping tasks to `scraping`; worker sends `scraper.tasks.run_completion` to `CELERY_BACKEND_QUEUE` (default `backend`). Do not start a separate worker Beat alongside it.

Check an existing `.env` for `CELERY_WORKER_CONCURRENCY`; set it to `3` if it overrides the new default. Multiple scraping workers multiply total concurrency. Discovery shares the scraping worker's slots.

Jobs transition `pending → queued → running → done/failed`. Failed restaurant jobs require manual retry, which returns them to `pending`; selected review-page retries use the same batching path. The API's retry `queued` count means accepted for dispatch. PostgreSQL pending counts appear in the application dashboard; Flower shows tasks once published to Celery.

The limit is ten new jobs per dispatch cycle, not ten jobs total in Redis. An execution lock and five-second cooldown suppress overlapping/catch-up dispatch ticks. Each publication holds a PostgreSQL row lock through commit; publishing errors leave that job pending for a later cycle. Duplicate delivery is guarded by execution leases and status checks.

## Manual setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m worker.run
```

Use the environment variables in `.env.example` to configure connections. The launcher installs dependencies automatically when needed.

Both Django and the worker must use the same `CELERY_BROKER_URL` and
`CELERY_QUEUE` (default `scraping`). The broker URL defaults to the existing
`REDIS_URL`/`REDIS_*` settings. `CELERY_WORKER_CONCURRENCY` defaults to 3.
PostgreSQL stores results; a Celery result backend is not required.

Before migrating, stop all RQ workers after allowing active work to finish.
The launcher recovers discovery jobs only; pending restaurant jobs are dispatched
by backend Celery Beat. Existing RQ messages cannot be consumed by Celery. Do not run the old
workers alongside it. Legacy RQ restaurant jobs must be explicitly moved to
pending after stopping the old workers; they are not automatically republished.
Per-job Redis execution leases and PostgreSQL status checks serialize duplicate
deliveries. Leases last 3660 seconds, exceeding the 3600-second task time limit;
crash recovery may wait for that lease to expire. Unacknowledged messages have
a 7200-second visibility timeout. Queued/running restaurant messages recover
through Celery's late acknowledgements, rather than a startup publication burst.
Existing Celery restaurant messages can finish normally during rollout.
Application failures retain the existing retry policy,
including manual restaurant/review retries;
Celery retries only execution-lease contention.

## Source organization and tests

`worker/services/` groups job orchestration and the discovery, restaurant,
review, and job-persistence stages (run completion is `scraper.services.finish_run_if_done` in Django, triggered by `scraper.tasks.run_completion`; Slack is `scraper.notifications`). Import pipeline functions from
`worker.services` and stage modules from `worker.services.discovery_service`,
`worker.services.restaurant_service`, `worker.services.review_service`, or
`worker.services.run_service`.

Offline tests live in `tests/`. Run them from this directory:

```bash
python -m unittest discover -s tests -v
```

Database integration tests live in `django/scraper/tests/` and run through
`python manage.py test scraper` from `django/`.

## Important

- Do not run `manage.py` in this folder; it has been removed.
- Do not run Django migrations from this folder. Run them from `django/` only.
- The worker shares the Django backend's PostgreSQL schema and Redis queue. It is independent of Django as a Python runtime, not a separate database or queue.
- The worker does scraping + job/scraped-data persistence only; Celery Beat, pending dispatch, run completion, and Slack notifications run in Django. `CELERY_BACKEND_QUEUE` (default `backend`) must match Django.
