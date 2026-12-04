from types import SimpleNamespace
from unittest import mock
from django.test import SimpleTestCase, override_settings
from scraper import services


@override_settings(CELERY_ENQUEUE=True, CELERY_TASK_DEFAULT_QUEUE="scraping-test")
class CeleryDispatchTests(SimpleTestCase):
    def setUp(self):
        self.job = SimpleNamespace(pk=7, attempts=2, retry_at=None)

    def test_dispatch_by_name_to_standalone_worker(self):
        with mock.patch.object(services, "get_celery_app") as get_app:
            services.enqueue_job(self.job)
        get_app.return_value.send_task.assert_called_once_with(
            "worker.tasks.execute_job", args=[7], task_id="scrape-job-7-a2",
            queue="scraping-test", eta=None,
        )

    def test_strict_publish_failure_propagates(self):
        with mock.patch.object(services, "get_celery_app") as get_app:
            get_app.return_value.send_task.side_effect = ConnectionError("offline")
            with self.assertRaises(ConnectionError):
                services.enqueue_job(self.job, strict=True)

    @override_settings(CELERY_ENQUEUE=False)
    def test_disabled_dispatch_does_not_contact_broker(self):
        with mock.patch.object(services, "get_celery_app") as get_app:
            services.enqueue_job(self.job)
        get_app.assert_not_called()
