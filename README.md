# Zomato Scraper Project

The project is split into three independent applications:

- `react/` — dashboard UI.
- `django/` — backend API, run/job creation, database models and migrations.
- `workers/` — standalone Python scraper workers. The worker package does not import Django or use Django ORM.

## Source layout

```text
django/
  accounts/              # Authentication app
    tests/               # Authentication and session tests
  scraper/               # API, models, run management and migrations
    tests/               # API and worker/database integration tests
  zomato_site/           # Django settings and root URLs
react/src/
  api/client.js          # HTTP and CSRF handling
  components/            # Reusable UI components
  pages/                 # Dashboard screens
  styles/global.css      # Shared application styles
  utils/format.js         # Display and formatting helpers
  App.jsx                # Application navigation and session state
  main.jsx               # React entry point
workers/
  worker/
    services/            # Job orchestration and pipeline stages
    tasks.py             # RQ entry point
    repository.py        # PostgreSQL persistence helpers
    zomato_*.py          # Zomato client, HTTP and extraction modules
  tests/                 # Offline standalone worker tests
  scraper/               # Compatibility entry points for older queued jobs
```

Worker pipeline stages live in `worker.services`: `discovery_service`,
`restaurant_service`, `review_service`, and `run_service`. The package exposes
`execute_db_job`; RQ jobs continue to use `worker.tasks.execute_job`.

## How the three parts work together

1. React sends a scraping request to Django.
2. Django creates the scrape-run and job records in PostgreSQL and pushes the job references into Redis/RQ.
3. A separately started process from `workers/` listens to the Redis queue. If no worker is running, jobs remain queued; scraping does not begin until a worker consumes them.
4. The worker uses `psycopg` to read/update the same PostgreSQL tables, uses the existing Zomato client for extraction, and sends the completion notification to Slack.
5. React reads progress and results through Django's API.

PostgreSQL and Redis are shared infrastructure; the worker is independent of Django as a runtime, not isolated from the backend's data or queue.

## Start the applications

Start PostgreSQL and Redis first.

### 1. Django backend

Use `django/.env.example` as a template for `django/.env`. Set a unique
`DJANGO_SECRET_KEY` to keep sessions valid across process restarts. When omitted,
Django generates an ephemeral development key for each process.

```bash
cd django
# activate your Django virtual environment
python manage.py migrate
python manage.py runserver
```

### 2. React dashboard

The landing page's Google login and Django's `/admin/` login use separate
sessions. Sign in to `/admin/` with a staff account's username and password;
create an initial administrator with `python manage.py createsuperuser` from
`django/`. Logging in or out of either interface does not sign you in or out of
the other. After deploying session separation, sign in to the admin again.

```bash
cd react
npm install
npm run dev
```

### 3. Standalone worker — start separately when ready to scrape

```bash
cd workers
cp .env.example .env
# Edit .env so PostgreSQL and Redis settings match django/zomato_site/settings.py
# Configure authorized session credentials in worker/cookies.txt
# Optional, if the existing Slack webhook is stored there:
cp ../django/scraper/slack_webhook.txt worker/slack_webhook.txt
./run_worker.sh
```

The worker launcher creates its own `.venv`, installs only the worker dependencies, and starts an RQ worker. It does not run `manage.py`, `django.setup()`, Django migrations, or Django ORM.

## Verification

Run these commands from each application's directory using its environment:

- `django/`: `python manage.py check` and `python manage.py test accounts scraper`.
  The integration tests require PostgreSQL and permission to create a test database.
- `react/`: `npm run build`.
- `workers/`: `python -m unittest discover -s tests -v`.

## Worker controls

- Start scraping: start `workers/run_worker.sh`.
- Stop scraping: press `Ctrl+C` in the worker terminal. Queued work remains in Redis for a worker to process later.
- Run multiple workers: start another terminal/process with the same worker command. They share the same Redis queue and PostgreSQL database.

## Important configuration

The values in `workers/.env` must point to the same PostgreSQL database and Redis queue used by Django. Django must apply migrations before the standalone worker is started. Keep `.env`, Zomato cookies, and Slack webhook files private; they are excluded from Git and from the redistributed ZIP.
