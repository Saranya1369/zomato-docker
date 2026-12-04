"""Start the standalone scraping worker (dispatch + Beat live in Django)."""
import argparse
import fcntl
from pathlib import Path
import signal
import subprocess
import sys
import time

from .config import QUEUE_NAME, WORKER_CONCURRENCY, WORKER_HOSTNAME
from .queue import recover_interrupted_jobs


def commands():
    celery = [sys.executable, "-m", "celery", "-A", "worker.celery_app:app"]
    return [
        ("scraping", celery + [
            "worker", "--loglevel=INFO", f"--queues={QUEUE_NAME}",
            "--pool=solo", "--concurrency=1", f"--hostname={WORKER_HOSTNAME}",
        ]),
    ]


def worker_only_commands():
    celery = [sys.executable, "-m", "celery", "-A", "worker.celery_app:app"]
    return [
        ("scraping", celery + [
            "worker", "--loglevel=INFO", f"--queues={QUEUE_NAME}",
            "--pool=solo", "--concurrency=1", f"--hostname={WORKER_HOSTNAME}",
        ]),
    ]


def supervise(cmds):
    children = []
    stopping = False

    def stop(signum, frame):
        nonlocal stopping
        stopping = True

    previous = {sig: signal.signal(sig, stop) for sig in (signal.SIGINT, signal.SIGTERM)}
    try:
        for name, command in cmds:
            print(f"[STARTUP] Starting {name}", flush=True)
            children.append((name, subprocess.Popen(command, start_new_session=True)))
        print("[READY] Scraping worker started. Backend Celery Beat dispatches pending jobs.", flush=True)
        while not stopping:
            for name, child in children:
                code = child.poll()
                if code is not None:
                    print(f"[STOP] {name} exited ({code}); shutting down the worker stack.", flush=True)
                    return code or 1
            time.sleep(0.5)
        return 0
    finally:
        for _, child in reversed(children):
            if child.poll() is None:
                child.terminate()
        for _, child in children:
            child.wait()
        for sig, handler in previous.items():
            signal.signal(sig, handler)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--worker-only", action="store_true", help="Run only scraping worker(s)")
    args = parser.parse_args()

    root = Path(__file__).resolve().parents[1]

    if not args.worker_only:
        with (root / ".worker-stack.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                print("The worker stack is already running from this folder.", flush=True)
                return 1
            recovered = recover_interrupted_jobs()
            print(f"[RECOVERY] Published {recovered} discovery jobs", flush=True)
            return supervise(commands())
    else:
        return supervise(worker_only_commands())


if __name__ == "__main__":
    sys.exit(main())
