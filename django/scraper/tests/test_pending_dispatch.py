from unittest import mock

from django.db import transaction
from django.test import TestCase
from django.utils import timezone
from datetime import timedelta

from scraper.models import Job, Restaurant, Review, ScrapeRun
from scraper.services import cancel_run, reconcile_stale_runs, finish_run_if_done
from scraper.tasks import dispatch_pending_restaurants
from scraper import tasks as scraper_tasks
from .test_scraper import (
    WorkerDatabaseMixin, worker_queue, worker_services,
    FakeZomato, card,
)


class PendingDispatchTests(WorkerDatabaseMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.run = ScrapeRun.objects.create(city_requested="Test", status="processing")

    def make_jobs(self, count, **fields):
        return [Job.objects.create(run=self.run, kind="restaurant", status="pending", **fields)
                for _ in range(count)]

    def test_47_jobs_dispatch_in_batches_without_republishing(self):
        jobs = self.make_jobs(47)
        with mock.patch.object(scraper_tasks.app, "send_task") as send:
            for dispatched, remaining in [(10, 37), (10, 27), (10, 17), (10, 7), (7, 0), (0, 0)]:
                self.assertEqual(dispatch_pending_restaurants(), dispatched)
                self.assertEqual(Job.objects.filter(status="pending").count(), remaining)
        self.assertEqual([call.kwargs["args"][0] for call in send.call_args_list], [job.pk for job in jobs])

    def test_restaurant_jobs_dispatch_while_discovery_is_running(self):
        discovery = Job.objects.create(run=self.run, kind="discover", status="queued")

        def discover(*args, **kwargs):
            for number in range(12):
                kwargs["on_new_restaurant"](card(number))
            discovery.refresh_from_db()
            self.assertEqual(discovery.status, "running")
            # Beat may publish discovered restaurants before URL discovery ends.
            self.assertEqual(dispatch_pending_restaurants(), 10)
            self.assertEqual(self.run.jobs.filter(kind="restaurant", status="pending").count(), 2)
            self.assertEqual(self.run.jobs.filter(kind="restaurant", status="queued").count(), 10)
            kwargs["on_new_restaurant"](card(12))
            return [], 13

        with FakeZomato(), mock.patch.object(worker_services.client, "discover_restaurants", side_effect=discover):
            self.assertTrue(worker_services.execute_db_job(discovery.pk))
        self.run.refresh_from_db()
        self.assertEqual(self.run.status, "processing")
        self.assertEqual(self.run.jobs.filter(kind="restaurant", status="pending").count(), 3)
        self.assertEqual(dispatch_pending_restaurants(), 3)
        self.assertEqual(self.run.jobs.filter(kind="restaurant", status="pending").count(), 0)
        self.assertEqual(self.run.jobs.filter(kind="restaurant", status="queued").count(), 13)

    def test_global_limit_and_single_available_job(self):
        self.make_jobs(7)
        other = ScrapeRun.objects.create(city_requested="Other", status="processing")
        for _ in range(4):
            Job.objects.create(run=other, kind="restaurant", status="pending")
        self.assertEqual(dispatch_pending_restaurants(100), 10)
        self.assertEqual(dispatch_pending_restaurants(), 1)

    def test_cancelled_inactive_failed_and_future_jobs_are_excluded(self):
        future = self.make_jobs(1, retry_at=timezone.now() + timedelta(hours=1))[0]
        failed = Job.objects.create(run=self.run, kind="restaurant", status="failed")
        for status, cancelled in [("processing", True), ("completed", False), ("failed", False)]:
            run = ScrapeRun.objects.create(city_requested="Skip", status=status, cancel_requested=cancelled)
            Job.objects.create(run=run, kind="restaurant", status="pending")
        Job.objects.create(run=self.run, kind="discover", status="pending")
        self.assertEqual(dispatch_pending_restaurants(), 0)
        future.refresh_from_db()
        failed.refresh_from_db()
        self.assertEqual((future.status, failed.status), ("pending", "failed"))

    def test_publish_failure_leaves_job_pending(self):
        job = self.make_jobs(1)[0]
        with self.assertRaises(ConnectionError), transaction.atomic():
            with mock.patch.object(scraper_tasks.app, "send_task", side_effect=ConnectionError("offline")):
                dispatch_pending_restaurants()
        job.refresh_from_db()
        self.assertEqual(job.status, "pending")
        self.assertEqual(dispatch_pending_restaurants(), 1)

    def test_pending_jobs_keep_run_active_and_can_be_cancelled(self):
        job = self.make_jobs(1)[0]
        reconcile_stale_runs()
        finish_run_if_done(self.run.pk)
        self.run.refresh_from_db()
        self.assertEqual(self.run.status, "processing")
        cancel_run(self.run)
        self.assertFalse(Job.objects.filter(pk=job.pk).exists())

    def test_cancel_removes_orphan_restaurants_but_preserves_shared_records(self):
        orphan = Restaurant.objects.create(
            city="Test", restaurant_url="https://example.invalid/orphan",
        )
        orphan_job = Job.objects.create(
            run=self.run, kind=Job.RESTAURANT, restaurant=orphan, status=Job.PENDING,
        )
        Review.objects.create(
            restaurant=orphan, review_id="orphan-review", page=2, position=0,
        )

        shared = Restaurant.objects.create(
            city="Test", restaurant_url="https://example.invalid/shared",
        )
        Job.objects.create(
            run=self.run, kind=Job.RESTAURANT, restaurant=shared, status=Job.PENDING,
        )
        other_run = ScrapeRun.objects.create(city_requested="Other", status="completed")
        retained_job = Job.objects.create(
            run=other_run, kind=Job.RESTAURANT, restaurant=shared, status=Job.DONE,
        )

        cancel_run(self.run)

        self.assertFalse(Job.objects.filter(pk=orphan_job.pk).exists())
        self.assertFalse(Restaurant.objects.filter(pk=orphan.pk).exists())
        self.assertFalse(Review.objects.filter(restaurant=orphan).exists())
        self.assertTrue(Restaurant.objects.filter(pk=shared.pk).exists())
        self.assertTrue(Job.objects.filter(pk=retained_job.pk).exists())
