# Standalone Zomato Worker

This is an independent Python/RQ worker. It does **not** import Django, load Django settings, use Django ORM, or run migrations. It connects directly to the same PostgreSQL tables used by the Django backend and consumes jobs from the shared Redis `default` queue.

## Setup

1. Copy `.env.example` to `.env` and set the same PostgreSQL and Redis values used by `django/`.
2. Configure authorized session credentials in `worker/cookies.txt` and the optional Slack webhook in `worker/slack_webhook.txt`. Do not commit either file.
3. Alternatively configure Slack using `SLACK_WEBHOOK_URL` in `.env`.
4. Ensure PostgreSQL migrations have already been applied by the Django backend.
5. Start Redis and PostgreSQL.
6. Run `./run_worker.sh` from this folder. Scraping starts only when this worker process is running and jobs are available in Redis.

The Django backend continues to create scrape-run/job records and enqueue `worker.tasks.execute_job` on the same Redis queue. The worker reads and updates the existing `scraper_*` PostgreSQL tables directly with psycopg.

## Manual setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m worker.run
```

Use the environment variables in `.env.example` to configure connections. The launcher installs dependencies automatically when needed.

## Source organization and tests

`worker/services/` groups job orchestration and the discovery, restaurant,
review, and run-completion stages. Import pipeline functions from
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
