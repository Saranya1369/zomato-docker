from unittest import mock
from importlib import import_module

from django.apps import apps
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from ..models import FailedRestaurant, Job, Restaurant, ReviewsFailed, ScrapeRun
from ..services import retry_failures
from . import test_scraper as worker_tests
from scraper import tasks as scraper_tasks


@override_settings(CELERY_ENQUEUE=False)
class ManualRetryTests(worker_tests.WorkerDatabaseMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.run = ScrapeRun.objects.create(city_requested="Test", status="completed", processing_target=1,
                                           jobs_failed=1, details_failed=1)
        self.restaurant = Restaurant.objects.create(restaurant_url="https://example.invalid/manual",
                                                    restaurant_name="Manual Cafe")
        self.job = Job.objects.create(run=self.run, restaurant=self.restaurant, kind="restaurant", status="failed",
                                      payload={"_result_counters": {"jobs_failed": 1, "details_failed": 1}})

    def test_button_queues_only_failed_records_from_selected_run_once(self):
        other = ScrapeRun.objects.create(city_requested="Other")
        other_job = Job.objects.create(run=other, restaurant=self.restaurant, kind="restaurant", status="failed")
        done = Job.objects.create(run=self.run, kind="discover", status="done")
        self.assertTrue(FailedRestaurant.objects.filter(pk=self.job.pk).exists())
        url = reverse("api_retry_restaurants", args=[self.run.pk])
        with mock.patch("scraper.services.enqueue_job") as enqueue:
            self.assertEqual(self.client.get(url).json()["failed_count"], 1)
            self.assertEqual(self.client.post(url).json()["job_ids"], [self.job.pk])
            self.assertEqual(self.client.post(url).json()["queued"], 0)
        enqueue.assert_not_called()
        self.job.refresh_from_db()
        self.assertEqual(self.job.status, Job.PENDING)
        other_job.refresh_from_db()
        done.refresh_from_db()
        self.run.refresh_from_db()
        self.assertEqual(other_job.status, "failed")
        self.assertEqual(done.status, "done")
        self.assertEqual((self.run.status, self.run.jobs_failed, self.run.details_failed), ("processing", 0, 0))

    def test_manual_retry_is_saved_even_when_redis_is_unavailable(self):
        page = ReviewsFailed.objects.create(job=self.job, restaurant_uuid=self.restaurant.restaurant_uuid,
                                          page_number=3, status="failed")
        with mock.patch("scraper.services.enqueue_job", side_effect=RuntimeError("Redis down")):
            result = retry_failures(self.run.pk, self.restaurant.pk)
        self.assertEqual(result["queued"], 1)
        self.assertEqual(len(result["errors"]), 0)
        self.job.refresh_from_db()
        self.run.refresh_from_db()
        page.refresh_from_db()
        self.assertEqual((self.job.status, page.status), ("pending", "queued"))
        self.assertEqual((self.run.status, self.run.jobs_failed), ("processing", 0))

    def test_review_button_is_run_scoped_and_fetches_only_failed_pages(self):
        other_run = ScrapeRun.objects.create(city_requested="Other")
        other_job = Job.objects.create(run=other_run, restaurant=self.restaurant, kind="restaurant", status="failed")
        other_page = ReviewsFailed.objects.create(job=other_job, restaurant_uuid=self.restaurant.restaurant_uuid,
                                                page_number=2, status="failed")
        for number in (2, 4):
            ReviewsFailed.objects.create(job=self.job, restaurant_uuid=self.restaurant.restaurant_uuid,
                                         page_number=number, status="failed")
        ReviewsFailed.objects.create(job=self.job, restaurant_uuid=self.restaurant.restaurant_uuid,
                                     page_number=3, status="completed")
        self.restaurant.details_saved = True
        self.restaurant.request_id = other_run.run_uuid
        self.restaurant.save()
        self.assertEqual(retry_failures(self.run.pk)["queued"], 0)
        url = reverse("api_retry_reviews", args=[self.run.pk, self.restaurant.pk])
        self.assertEqual(self.client.post(url).json()["queued"], 1)
        scraper_tasks.dispatch_pending_restaurants()
        with mock.patch.object(worker_tests.worker_services.client, "create_session", return_value=mock.Mock()), \
                mock.patch.object(worker_tests.worker_services.client, "fetch_review_page", side_effect=[
                    ([("r2", "Good")], 3, 2), ([("r4", "Nice")], 5, 2),
                ]) as fetch, \
                mock.patch.object(worker_tests.worker_services, "process_restaurant") as full_scrape:
            self.assertTrue(worker_tests.worker_services.execute_db_job(self.job.pk))
        self.assertEqual([call.args[2] for call in fetch.call_args_list], [2, 4])
        full_scrape.assert_not_called()
        other_page.refresh_from_db()
        other_job.refresh_from_db()
        self.assertEqual((other_page.status, other_job.status), ("failed", "failed"))
        self.assertEqual(self.job.failed_review_pages.filter(status="completed").count(), 3)
        self.assertEqual(set(self.restaurant.reviews.values_list("request_id", flat=True)), {self.run.run_uuid})
        self.run.refresh_from_db()
        self.assertEqual((self.run.jobs_done, self.run.jobs_failed, self.run.details_passed), (1, 0, 1))

    def test_retry_failure_waits_for_another_click_and_keeps_counts_stable(self):
        for _ in range(2):
            self.assertEqual(retry_failures(self.run.pk)["queued"], 1)
            scraper_tasks.dispatch_pending_restaurants()
            with mock.patch.object(worker_tests.worker_services, "process_restaurant", side_effect=ValueError("broken")), \
                    mock.patch.object(worker_tests.worker_queue, "enqueue_job_id") as auto_enqueue:
                self.assertFalse(worker_tests.worker_services.execute_db_job(self.job.pk))
                auto_enqueue.assert_not_called()
            self.run.refresh_from_db()
            self.assertEqual((self.run.jobs_done, self.run.jobs_failed), (0, 1))
            self.assertFalse(worker_tests.worker_services.execute_db_job(self.job.pk))

    def test_admin_keeps_same_restaurant_in_different_runs(self):
        other_run = ScrapeRun.objects.create(city_requested="Other")
        Job.objects.create(run=other_run, restaurant=self.restaurant, kind="restaurant", status="failed")
        user = get_user_model().objects.create_superuser("retryadmin", "retry@example.com", "password")
        self.client.post(reverse("admin:login"), {"username": user.username, "password": "password"})
        response = self.client.get(reverse("admin:scraper_failedrestaurant_changelist"), follow=True)
        self.assertContains(response, str(self.run.run_uuid))
        self.assertContains(response, str(other_run.run_uuid))

    def test_initial_review_failure_is_persisted_then_manual_success_replaces_counters(self):
        self.job.status = "queued"
        self.job.payload = {}
        self.job.save()
        ScrapeRun.objects.filter(pk=self.run.pk).update(status="processing", jobs_failed=0, details_failed=0)

        def extract(session, item, **kwargs):
            kwargs["on_page_error"](2, ValueError("timeout"), "partial_error")
            return "", 1, "partial_error"

        with mock.patch.object(worker_tests.worker_services.client, "create_session", return_value=mock.Mock()), \
                mock.patch.object(worker_tests.worker_services.client, "restaurant_details", return_value={"address": "Test Street"}), \
                mock.patch.object(worker_tests.worker_services.client, "extract_reviews", side_effect=extract):
            self.assertFalse(worker_tests.worker_services.execute_db_job(self.job.pk))
        self.job.refresh_from_db()
        self.run.refresh_from_db()
        self.assertEqual(self.job.status, "failed")
        self.assertEqual(self.job.failed_review_pages.get().status, "failed")
        self.assertTrue(FailedRestaurant.objects.filter(pk=self.job.pk).exists())
        self.assertEqual((self.run.jobs_failed, self.run.details_passed, self.run.reviews_failed), (1, 1, 1))
        self.assertEqual(retry_failures(self.run.pk, self.restaurant.pk)["queued"], 1)
        scraper_tasks.dispatch_pending_restaurants()
        with mock.patch.object(worker_tests.worker_services.client, "create_session", return_value=mock.Mock()), \
                mock.patch.object(worker_tests.worker_services.client, "fetch_review_page", return_value=([("r2", "Good")], 3, 1)):
            self.assertTrue(worker_tests.worker_services.execute_db_job(self.job.pk))
        self.run.refresh_from_db()
        self.assertEqual((self.run.jobs_done, self.run.jobs_failed, self.run.details_passed, self.run.reviews_failed), (1, 0, 1, 0))

    def test_cancelled_run_and_wrong_restaurant_are_rejected(self):
        self.run.cancel_requested = True
        self.run.save()
        response = self.client.post(reverse("api_retry_restaurants", args=[self.run.pk]))
        self.assertEqual(response.status_code, 409)
        response = self.client.post(reverse("api_retry_reviews", args=[self.run.pk, self.restaurant.pk + 100]))
        self.assertEqual(response.status_code, 404)

    def test_migration_parks_legacy_automatic_retries_but_keeps_fresh_jobs(self):
        Job.objects.filter(pk=self.job.pk).update(status="queued", attempts=1)
        page = ReviewsFailed.objects.create(job=self.job, restaurant_uuid=self.restaurant.restaurant_uuid,
                                          page_number=2, status="queued")
        fresh_restaurant = Restaurant.objects.create(restaurant_url="https://example.invalid/fresh")
        fresh_job = Job.objects.create(run=self.run, restaurant=fresh_restaurant, kind="restaurant")
        migration = import_module("scraper.migrations.0014_manual_retries")
        migration.park_existing_automatic_retries(apps, None)
        self.job.refresh_from_db()
        fresh_job.refresh_from_db()
        page.refresh_from_db()
        self.assertEqual((self.job.status, page.status), ("failed", "failed"))
        self.assertEqual(fresh_job.status, "queued")
        self.assertFalse(worker_tests.worker_services.execute_db_job(self.job.pk))
