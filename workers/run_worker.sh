#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
if [[ -f .env ]]; then set -a; source .env; set +a; fi
if [[ ! -d .venv ]]; then
  python3 -m venv .venv
fi
.venv/bin/python -m pip install -r requirements.txt

MODE="${1:-stack}"

if [[ "$MODE" == "worker" ]]; then
  HOSTNAME="${2:-${CELERY_WORKER_HOSTNAME:-scraper@%h}}"
  exec .venv/bin/python -m celery -A worker.celery_app:app worker --loglevel=INFO --queues=scraping --pool=solo --concurrency=1 --hostname="$HOSTNAME"
else
  exec .venv/bin/python -m worker.run
fi
