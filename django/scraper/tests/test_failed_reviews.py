"""Exercise the standalone worker against Django's isolated PostgreSQL test database."""
import sys
import json
from contextlib import nullcontext
from pathlib import Path
from unittest import mock

from django.contrib.auth import get_user_model
from django.db import connection, IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse

from ..models import Job, Restaurant, ReviewsFailed, ScrapeRun
from ..services import retry_failures
from .. import services as scraper_services


class FailedReviewTests(TestCase):
    def setUp(self):
        worker_path = str(Path(__file__).resolve().parents[3] / "workers")
        with mock.patch.object(sys, "path", [worker_path, *sys.path]):
            from worker import services, queue
        self.worker = services
        self.queue = queue
        self.run = ScrapeRun.objects.create(
            city_requested="Testville", status=ScrapeRun.PROCESSING, processing_target=1,
        )
        self.restaurant = Restaurant.objects.create(
            restaurant_url="https://example.invalid/cafe/info", restaurant_id="123",
            restaurant_name="Retry Cafe", total_reviews=20,
        )
        self.job = Job.objects.create(
            run=self.run, kind=Job.RESTAURANT, restaurant=self.restaurant,
            payload={"restaurant_url": self.restaurant.restaurant_url, "restaurant_id": "123"},
        )

        def one(cursor, sql, params=()):
            cursor.execute(sql, params)
            row = cursor.fetchone()
            result = dict(zip([col[0] for col in cursor.description], row)) if row is not None else None
            if result and isinstance(result.get("payload"), str):
                result["payload"] = json.loads(result["payload"])
            return result

        from worker import repository
        from worker.services import discovery_service
        from worker.services import review_service
        from worker.services import run_service

        patches = [
            mock.patch.object(services, "connection", side_effect=lambda: nullcontext(connection)),
            mock.patch.object(repository, "connection", side_effect=lambda: nullcontext(connection)),
            mock.patch.object(review_service, "connection", side_effect=lambda: nullcontext(connection)),
            mock.patch.object(run_service, "connection", side_effect=lambda: nullcontext(connection)),
            mock.patch.object(discovery_service, "connection", side_effect=lambda: nullcontext(connection)),
            mock.patch.object(services, "one", side_effect=one),
            mock.patch.object(repository, "one", side_effect=one),
            mock.patch.object(review_service, "one", side_effect=one),
            mock.patch.object(discovery_service, "one", side_effect=one),
            mock.patch.object(scraper_services, "notify_run_completed"),
            mock.patch.object(services.client, "create_session", return_value=mock.Mock()),
        ]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)

    def queue_failure(self, page=3):
        with mock.patch.object(self.queue, "enqueue_failed_review_page") as enqueue:
            self.worker.record_failed_review(
                self.worker.fetch_job(self.job.pk),
                self.worker.fetch_restaurant(self.restaurant.pk), page, "HTTP 500",
            )
        enqueue.assert_not_called()
        Job.objects.filter(pk=self.job.pk).update(status=Job.FAILED)
        ScrapeRun.objects.filter(pk=self.run.pk).update(jobs_failed=1, reviews_failed=1)
        return ReviewsFailed.objects.get(restaurant_uuid=self.restaurant.restaurant_uuid, page_number=page)

    def test_each_review_retry_requires_a_click_without_whole_restaurant_retry(self):
        failure = self.queue_failure()
        with mock.patch.object(self.worker.client, "fetch_review_page", side_effect=ValueError("bad page")) as fetch, \
                mock.patch.object(self.queue, "enqueue_failed_review_page") as enqueue, \
                mock.patch.object(self.worker, "process_restaurant") as full_scrape:
            for _ in range(4):
                self.assertFalse(self.worker.execute_db_job(self.job.pk))
                with mock.patch("scraper.services.enqueue_job"):
                    self.assertEqual(retry_failures(self.run.pk, self.restaurant.pk)["queued"], 1)
                # Simulate the dispatcher transition; dispatcher SQL is tested separately.
                Job.objects.filter(pk=self.job.pk).update(status=Job.QUEUED)
                self.worker.execute_db_job(self.job.pk)
        scraper_services.finish_run_if_done(self.run.pk)
        failure.refresh_from_db()
        self.job.refresh_from_db()
        self.run.refresh_from_db()
        self.assertEqual((failure.retry_count, failure.status), (4, "failed"))
        self.assertIn("bad page", failure.error_message)
        self.assertEqual(fetch.call_count, 4)
        enqueue.assert_not_called()
        self.assertEqual(self.job.attempts, 4)
        self.assertEqual(self.job.status, Job.FAILED)
        self.assertIn("bad page", self.job.error)
        self.assertEqual(self.run.jobs_done, 0)
        self.assertEqual(self.run.jobs_failed, 1)
        self.assertEqual(self.run.reviews_failed, 1)
        self.assertEqual(self.run.processed_jobs, 1)
        self.assertEqual(self.run.status, ScrapeRun.COMPLETED)
        full_scrape.assert_not_called()
        self.assertFalse(self.worker.execute_db_job(self.job.pk))

    def test_success_fetches_only_failed_page_and_keeps_completed_record(self):
        failure = self.queue_failure(page=7)
        with mock.patch("scraper.services.enqueue_job"):
            retry_failures(self.run.pk, self.restaurant.pk)
        Job.objects.filter(pk=self.job.pk).update(status=Job.QUEUED)
        with mock.patch.object(self.worker.client, "fetch_review_page", return_value=([("r7", "good")], 8, 20)) as fetch, \
                mock.patch.object(self.worker.client, "extract_reviews") as pagination, \
                mock.patch.object(self.worker.client, "restaurant_details") as details:
            self.worker.execute_db_job(self.job.pk)
        failure.refresh_from_db()
        self.assertEqual((failure.status, failure.retry_count), ("completed", 1))
        self.assertEqual(fetch.call_args.args[2], 7)
        self.assertEqual(list(self.restaurant.reviews.values_list("page", flat=True)), [7])
        pagination.assert_not_called()
        details.assert_not_called()

    def test_extraction_failure_is_persisted_without_enqueue(self):
        def extract(session, item, **kwargs):
            kwargs["on_page_error"](3, ValueError("broken"), "partial_error")
            return "", 20, "partial_error"

        def enqueue(*args):
            self.job.refresh_from_db()
            self.assertEqual(self.job.status, Job.QUEUED)

        with mock.patch.object(self.worker.client, "extract_reviews", side_effect=extract), \
                mock.patch.object(self.queue, "enqueue_failed_review_page", side_effect=enqueue):
            result = self.worker.review_restaurant(
                self.worker.fetch_job(self.job.pk), mock.Mock(),
                self.worker.fetch_restaurant(self.restaurant.pk), self.job.payload,
            )
        self.assertTrue(result["reviews_failed"])
        self.assertEqual(ReviewsFailed.objects.get().page_number, 3)

    def test_failed_review_admin_and_database_uniqueness(self):
        self.queue_failure()
        with self.assertRaises(IntegrityError), transaction.atomic():
            ReviewsFailed.objects.create(
                job=self.job, restaurant_uuid=self.restaurant.restaurant_uuid, page_number=3,
            )
        admin = get_user_model().objects.create_superuser("page-admin", "admin@example.com", "password")
        self.client.post(
            reverse("admin:login"),
            {"username": admin.get_username(), "password": "password"},
        )
        response = self.client.get(reverse("admin:scraper_reviewsfailed_changelist"))
        self.assertContains(response, "Failed reviews")
        self.assertContains(response, "HTTP 500")
        self.assertContains(self.client.get(reverse("admin:index")), "Failed reviews — page-level retry status")

    def test_single_page_client_requests_exact_page(self):
        from worker import zomato_reviews as reviews

        with mock.patch.object(reviews, "request_json", return_value={}) as request, \
                mock.patch.object(reviews, "extract_review_items", return_value=([("r9", "good")], {"currentPage": 9})):
            self.worker.client.fetch_review_page(mock.Mock(), self.job.payload, 9)
        request.assert_called_once()
        self.assertEqual(request.call_args.kwargs["params"]["page"], "9")

    def test_queue_uses_page_specific_task_id(self):
        with mock.patch.object(self.queue, "_enqueue_task") as enqueue:
            self.queue.enqueue_failed_review_page(self.job.pk, 42, 2)
        self.assertEqual(enqueue.call_args.args[1], f"scrape-job-{self.job.pk}-page-42-r2")

    def test_first_page_network_failure_is_reported(self):
        from worker import zomato_reviews as reviews

        callback = mock.Mock()
        with mock.patch.object(reviews, "get_page", side_effect=ConnectionError("offline")):
            result = self.worker.client.extract_reviews(mock.Mock(), self.job.payload, on_page_error=callback)
        self.assertEqual(result[2], "partial_error")
        self.assertEqual(callback.call_args.args[0], 1)

    def test_recording_failure_does_not_need_redis(self):
        with mock.patch.object(self.queue, "enqueue_failed_review_page", side_effect=RuntimeError("Redis unavailable")):
            self.worker.record_failed_review(
                self.worker.fetch_job(self.job.pk), self.worker.fetch_restaurant(self.restaurant.pk), 3, "HTTP 500",
            )
        failure = ReviewsFailed.objects.get()
        self.assertEqual(failure.status, "failed")
        self.assertEqual(failure.error_message, "HTTP 500")

    def test_recording_failure_preserves_attempt_count_and_never_requeues(self):
        failure = self.queue_failure()
        ReviewsFailed.objects.filter(pk=failure.pk).update(retry_count=3, status="failed")
        with mock.patch.object(self.queue, "enqueue_failed_review_page") as enqueue:
            self.worker.record_failed_review(
                self.worker.fetch_job(self.job.pk), self.worker.fetch_restaurant(self.restaurant.pk), 3, "still broken",
            )
        failure.refresh_from_db()
        self.assertEqual((failure.retry_count, failure.status), (3, "failed"))
        enqueue.assert_not_called()


    def test_worker_saved_data_requires_details(self):
        self.restaurant.reviews.create(
            review_id="r1", review_text="Good food",
            page=1, position=0,
        )
        self.assertFalse(
            self.worker.has_saved_data(self.restaurant.pk)
        )

        Restaurant.objects.filter(pk=self.restaurant.pk).update(
            details_saved=True
        )
        self.assertTrue(
            self.worker.has_saved_data(self.restaurant.pk)
        )

    def test_worker_accepts_confirmed_no_reviews(self):
        Restaurant.objects.filter(pk=self.restaurant.pk).update(
            details_saved=True,
            review_status="complete",
            total_reviews=0,
        )
        self.assertTrue(
            self.worker.has_saved_data(self.restaurant.pk)
        )

    def test_worker_rejects_missing_reviews(self):
        Restaurant.objects.filter(pk=self.restaurant.pk).update(
            details_saved=True,
            review_status="complete",
            total_reviews=20,
        )
        self.assertFalse(
            self.worker.has_saved_data(self.restaurant.pk)
        )

    def test_worker_details_failure_counter(self):
        Job.objects.filter(pk=self.job.pk).update(
            attempts=self.worker.JOB_RETRIES
        )

        with mock.patch.object(
            self.worker.client,
            "restaurant_details",
            side_effect=ValueError("Details failed"),
        ):
            self.worker.execute_db_job(self.job.pk)

        self.job.refresh_from_db()
        self.run.refresh_from_db()

        self.assertEqual(self.job.status, Job.FAILED)
        self.assertEqual(self.run.jobs_done, 0)
        self.assertEqual(self.run.jobs_failed, 1)
        self.assertEqual(self.run.details_failed, 1)
        self.assertEqual(self.run.reviews_failed, 0)
