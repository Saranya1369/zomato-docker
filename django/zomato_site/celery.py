"""Producer application; scraping tasks live in the worker."""
import os

from celery import Celery

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "zomato_site.settings")

app = Celery("zomato", include=["scraper.tasks"])
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()
