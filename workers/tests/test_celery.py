"""Queue boundary tests without a broker, database, or scraping requests."""
from unittest import TestCase, mock
from celery.exceptions import Retry
from worker import queue, tasks


class CeleryWorkerTests(TestCase):
    def test_no_beat_schedule_on_worker(self):
        self.assertFalse(getattr(tasks.app.conf, "beat_schedule", None))

    def test_delayed_dispatch(self):
        with mock.patch.object(queue.app, "send_task") as send:
            queue.enqueue_failed_review_page(7, 42, 2, delay=15)
        send.assert_called_once_with(
            "worker.tasks.execute_job", args=[7],
            task_id="scrape-job-7-page-42-r2", queue=queue.QUEUE_NAME,
            countdown=15,
        )

    def test_live_job_is_not_recovered_or_executed(self):
        with mock.patch.object(tasks, "Redis") as redis, \
                mock.patch("worker.db.connection") as connection, \
                mock.patch.object(tasks, "execute_db_job") as execute, \
                mock.patch.object(tasks.execute_job, "retry", side_effect=Retry):
            redis.from_url.return_value.lock.return_value.acquire.return_value = False
            with self.assertRaises(Retry):
                tasks.execute_job.run(7)
        connection.assert_not_called()
        execute.assert_not_called()

    def test_execution_error_releases_lease(self):
        with mock.patch.object(tasks, "Redis") as redis, \
                mock.patch("worker.db.connection"), \
                mock.patch.object(tasks, "execute_db_job", side_effect=RuntimeError("db")):
            lock = redis.from_url.return_value.lock.return_value
            lock.acquire.return_value = True
            with self.assertRaises(RuntimeError):
                tasks.execute_job.run(7)
            lock.release.assert_called_once()
