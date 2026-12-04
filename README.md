# Zomato Scraper — Django REST Framework Edition

## Run with Docker (7 containers)

Docker Compose starts seven containers: PostgreSQL, Redis, the Django API,
a Celery worker, Celery Beat, one scraper-worker container running three worker
processes, and the built React dashboard behind Nginx. The dashboard and API are
available together at <http://localhost:8080>.
Each app's Dockerfile and build exclusions live alongside its source in
`django/`, `workers/`, and `react/`; the root `docker-compose.yml` coordinates
the full stack.

1. Install Docker Engine with the Compose plugin.
2. From the project root, create a root `.env` to configure Google sign-in (the
   same client ID is used by the React app and Django API):

   ```dotenv
   GOOGLE_CLIENT_ID=your-google-oauth-client-id.apps.googleusercontent.com
   GOOGLE_ALLOWED_EMAILS=saranya.vuyyuri@gamyam.co
   ```

   Create an OAuth 2.0 Client ID of type **Web application** in Google Cloud
   Console. Add `http://localhost:8080` under **Authorized JavaScript origins**.
   For persistent/non-local deployment also set `POSTGRES_PASSWORD` and
   `DJANGO_SECRET_KEY`. The defaults are intended only for local development.
   Configure `SLACK_WEBHOOK_URL` if desired.
3. Build and start all seven services:

   ```bash
   docker compose up --build -d
   docker compose ps
   ```

   The API container applies database migrations and collects static files on
   startup. Open <http://localhost:8080>. Django admin is at
   <http://localhost:8080/admin/>; create an administrator with:

   ```bash
   docker compose exec backend python manage.py createsuperuser
   ```

   To follow logs, run `docker compose logs -f`. Stop with
   `docker compose down`; persistent PostgreSQL data remains in the named
   `postgres_data` volume. `docker compose down -v` also deletes that data.

Celery Beat and the Django backend/dispatcher Celery worker run as separate
services. The scraper-worker container runs with concurrency 3, so it processes
up to three scraping tasks at once. Configure authorized
scraper session credentials in `workers/cookies.txt` before using real Zomato
scraping; that private file is excluded from the Docker build context.

This working copy is located at `/home/saranya1369/Documents/zomato-rest`.
The original project is at `/home/saranya1369/Documents/zomato`; its verified
file backup is at `/home/saranya1369/Documents/zomato-backup-2026-11-28`.
The backup includes Git history, local configuration, and uncommitted work.
It does not include a PostgreSQL database dump or Redis snapshot.

## REST Framework conversion

The JSON API and authentication endpoints use DRF function-based views,
request parsers, content negotiation, and responses. Run creation uses a DRF
serializer for validation. Existing API paths and successful response shapes
are retained for the React dashboard. CSV downloads and server-rendered pages
continue to use Django views.

Open `http://localhost:8000/api/` or `http://localhost:8000/api/runs/` in a
browser for DRF's browsable API. API clients receive JSON by default.
Session authentication is enabled; authenticated writes require a CSRF token,
which the React client already sends. Login and logout also require CSRF for
anonymous requests. API access retains the original public-access policy.
DRF parsing and method errors use the standard `detail` response field.

The copied `.env` files currently use the original PostgreSQL database and Redis
queue. To use independent data, provision a separate database and Redis database
number and update both `django/.env` and `workers/.env` consistently before
running migrations or starting workers.

### Start this copy

The Django virtual environment's activation scripts have been regenerated for
this folder. You can use `source .venv/bin/activate`, or invoke its Python
directly as below. Use `python -m pip` to install packages into that environment.

```bash
cd /home/saranya1369/Documents/zomato-rest/django
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python manage.py migrate
.venv/bin/python manage.py runserver
```

In another terminal:

```bash
cd /home/saranya1369/Documents/zomato-rest/react
npm install
npm run dev
```

The existing application and worker instructions follow below.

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
    tasks.py             # Celery entry point
    repository.py        # PostgreSQL persistence helpers
    zomato_*.py          # Zomato client, HTTP and extraction modules
  tests/                 # Offline standalone worker tests
  scraper/               # Compatibility entry points for older queued jobs
```

Worker pipeline stages live in `worker.services`: `discovery_service`,
`restaurant_service`, `review_service`, and `run_service`. The package exposes
`execute_db_job`; Celery tasks use `worker.tasks.execute_job`.

## How the three parts work together

1. React sends a scraping request to Django.
2. Django creates the scrape-run and discovery job in PostgreSQL and publishes discovery through Celery. Discovery saves restaurant jobs as pending; **Django** Celery Beat dispatches up to 10 every 5 seconds to Redis.
3. A separately started process from `workers/` listens to the Redis queue. If no worker is running, jobs remain queued; scraping does not begin until a worker consumes them.
4. The worker uses `psycopg` to read/update the same PostgreSQL tables, uses the existing Zomato client for extraction, and signals Django (`scraper.tasks.run_completion`); **Django marks the run completed and sends the Slack notification**.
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
./run_worker.sh
```

The worker launcher creates its own `.venv`, installs worker dependencies, and starts **scraping worker only**; Celery Beat, dispatching, completion, and Slack run in **Django** (`celery -A zomato_site worker -Q backend,dispatcher` + `celery -A zomato_site beat`). It does not run `manage.py`, `django.setup()`, Django migrations, or Django ORM.

### Switching from RQ to Celery

1. Let active scraping finish and stop all old RQ worker processes before starting Celery.
2. Install the updated `django/requirements.txt` in Django's environment and restart Django.
3. Set the same `CELERY_BROKER_URL` (optional; defaults to `REDIS_URL`/`REDIS_*`)
   and `CELERY_QUEUE` (default `scraping`) in both environments.
4. Apply migration `0015_pending_dispatch`, then start `workers/run_worker.sh`,
   which starts scraping. Backend Beat + dispatcher + completion run in Django. See `workers/README.md` for
   commands, Flower monitoring, and legacy RQ job handling. Scraping concurrency
   defaults to 3; check existing `.env` overrides.

RQ messages are incompatible with Celery. The new `scraping` queue is separate;
do not restart old RQ workers after switching. No Redis flush is needed.
Database job records remain the source of status/results; no Celery result backend
is required. Backend (`django/`) Celery Beat schedules restaurant dispatch; delayed discovery tasks use
Celery ETA/countdown.
The dependency bounds support the current Redis 6.0 server (Kombu 5.7 needs 6.2+).

## Verification

Run these commands from each application's directory using its environment:

- `django/`: `python manage.py check` and `python manage.py test accounts scraper`.
  The integration tests require PostgreSQL and permission to create a test database.
- `react/`: `npm run build`.
- `workers/`: `python -m unittest discover -s tests -v`.

## Worker controls

### Manual failure retries

- Failed restaurant jobs remain in PostgreSQL's `scraper_failedrestaurant` table
  (linked to `scraper_job` through `job_ptr_id`). They are not automatically requeued.
- On a React run page, **Retry Failed Restaurants** queues only that run's failed
  restaurant jobs. Jobs with outstanding review-page failures use the separate
  review retry button instead.
- Open a restaurant from a run, then use **Retry Failed Review Pages** inside its
  details. Only recorded failed pages for that restaurant job are fetched; saved
  details and successful pages are preserved. When opening a restaurant outside
  a run, select the request in the failed-review section.
- Another failure requires another click. Manual review retries have no automatic
  three-attempt limit. Duplicate clicks do not enqueue already queued/running jobs.
- Admin → Failed restaurants now displays Job ID and the job's actual Request UUID,
  keeps different runs separate, and defaults to currently failed jobs. Choose
  **All (including resolved)** in the status filter to see history.

To deploy this change, stop Django and all workers using this database, run
`django/.venv/bin/python django/manage.py migrate` from the repository root, then
restart Django and the workers and reload React. Migration `0014_manual_retries`
changes review failure uniqueness to `(job, page_number)`, captures all failed
restaurant jobs, and parks existing queued automatic retries as failed. Apply it
before starting the updated worker code.

- Start scraping: start `workers/run_worker.sh`.
- Stop scraping: press `Ctrl+C` in the worker terminal. Queued work remains in Redis for a worker to process later.
- The standard launcher starts scraping. Additional scraping-only workers can be launched with Celery directly; they increase total scraping concurrency. Beat runs on the **Django** backend; do not launch additional Beat schedulers.

## Important configuration

The values in `workers/.env` must point to the same PostgreSQL database and Redis queue used by Django. Django must apply migrations before the standalone worker is started. Keep `.env`, Zomato cookies, and Slack webhook files private; they are excluded from Git and from the redistributed ZIP. Slack is configured on the **Django** side (`django/scraper/slack_webhook.txt` or `SLACK_WEBHOOK_URL`), not the worker.
