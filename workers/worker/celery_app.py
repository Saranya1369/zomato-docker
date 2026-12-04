"""Celery application independent of Django; PostgreSQL stores job results."""
from celery import Celery
from celery.signals import after_setup_logger, after_setup_task_logger, celeryd_init
from .config import CELERY_BROKER_URL, QUEUE_NAME
from .worker_logging import configure_worker_identity, configure_worker_logging

after_setup_logger.connect(configure_worker_logging)
after_setup_task_logger.connect(configure_worker_logging)
celeryd_init.connect(configure_worker_identity)

app = Celery("zomato_worker", broker=CELERY_BROKER_URL, include=["worker.tasks"])
app.conf.update(
    task_default_queue=QUEUE_NAME,
    task_serializer="json",
    accept_content=["json"],
    task_ignore_result=True,
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    task_time_limit=3600,
    worker_prefetch_multiplier=1,
    worker_send_task_events=True,
    task_send_sent_event=True,
    worker_redirect_stdouts_level="INFO",
    worker_log_color=False,
    worker_log_format="[%(asctime)s: %(worker_label)s] %(message)s",
    worker_task_log_format="[%(asctime)s: %(worker_label)s] %(message)s",
    broker_connection_retry_on_startup=True,
    broker_transport_options={"visibility_timeout": 7200},
)
