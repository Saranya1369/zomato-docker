"""RQ entry point. This module imports no Django code."""
import os, socket
from rq import get_current_job
from .services import execute_db_job

def execute_job(job_id):
    rq_job=get_current_job()
    worker_name=getattr(rq_job,"worker_name",None) if rq_job else None
    worker_name=worker_name or f"rq-{socket.gethostname()}-{os.getpid()}"
    return execute_db_job(job_id,worker_name=worker_name)
