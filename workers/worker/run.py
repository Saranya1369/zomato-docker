"""Start the configured RQ worker without requiring Django or rq CLI parsing."""
from redis import Redis
from rq import Queue, Worker
from .config import REDIS_URL, QUEUE_NAME
from .queue import recover_interrupted_jobs

def main():
    connection = Redis.from_url(REDIS_URL)
    queue = Queue(QUEUE_NAME, connection=connection, default_timeout=3600)
    print(f"[WORKER] Listening on Redis queue '{QUEUE_NAME}'", flush=True)
    recovered = recover_interrupted_jobs()
    print(f"[RECOVERY] Total recovered jobs: {recovered}", flush=True)
    Worker([queue], connection=connection).work(with_scheduler=True)

if __name__ == "__main__":
    main()
