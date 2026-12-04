"""Shared worker logging and identification."""

import logging
from .config import WORKER_HOSTNAME


_worker_hostname = WORKER_HOSTNAME


def configure_worker_identity(sender=None, **kwargs):
    global _worker_hostname
    if sender:
        _worker_hostname = sender


class WorkerLabelFilter(logging.Filter):
    def filter(self, record):
        name = record.processName
        record.worker_label = (
            f"{_worker_hostname}/{name}"
            if name.startswith("Worker-")
            else _worker_hostname if name == "MainProcess" else f"{_worker_hostname}/{name}"
        )
        return True


def configure_worker_logging(logger, **kwargs):
    for handler in logger.handlers:
        if not any(isinstance(f, WorkerLabelFilter) for f in handler.filters):
            handler.addFilter(WorkerLabelFilter())


def threading_name(): return _worker_hostname


def log(msg): print(msg, flush=True)
