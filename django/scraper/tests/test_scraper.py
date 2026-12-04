"""Offline tests: no Zomato access or cookies needed. Run: python manage.py test scraper"""
import json
import os
import tempfile
from pathlib import Path
from unittest import mock

import requests
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .. import services
from scraper import notifications as scraper_notifications
from scraper import tasks as scraper_tasks
from ..models import FailedRestaurant, Job, Location, Restaurant, Review, ScrapeRun


import sys
from contextlib import nullcontext
from django.db import connection

worker_path = str(Path(__file__).resolve().parents[3] / "workers")

with mock.patch.object(sys, "path", [worker_path, *sys.path]):
    from worker import services as worker_services
    from worker import zomato_session
    from worker import zomato_http
    from worker import zomato_location
    from worker import zomato_discovery
    from worker import zomato_reviews
    from worker import repository
    from worker.services import discovery_service
    from worker.services import review_service
    from worker.services import run_service
    from worker import queue as worker_queue
    from worker import db as worker_db


class WorkerDatabaseMixin:
    """Run standalone workers against the isolated test database."""

    def setUp(self):
        super().setUp()

        def one(cursor, sql, params=()):
            cursor.execute(sql, params)
            row = cursor.fetchone()

            if row is None:
                return None

            result = dict(zip(
                [col[0] for col in cursor.description], row
            ))

            if isinstance(result.get("payload"), str):
                result["payload"] = json.loads(result["payload"])

            return result

        modules = (
            worker_db,
            worker_services,
            repository,
            discovery_service,
            review_service,
            run_service,
        )

        patches = []

        for module in modules:
            patches.extend([
                mock.patch.object(
                    module, "connection",
                    side_effect=lambda: nullcontext(connection),
                ),
                mock.patch.object(module, "one", side_effect=one),
            ])

        patches.extend([
            mock.patch.object(worker_queue.app, "send_task"),
            mock.patch.object(scraper_tasks.app, "send_task"),
            mock.patch.object(worker_queue, "enqueue_job_id"),
            mock.patch.object(worker_queue, "enqueue_failed_review_page"),
            mock.patch.object(services, "notify_run_completed"),
            mock.patch.object(worker_services, "JOB_RETRY_DELAY", 0),
            mock.patch.object(services, "enqueue_job"),
            mock.patch.object(services, "cancel_celery_job"),
        ])

        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)


CITY = {"city_name": "Testville"}
SEARCH_STATE = {"search_id": "s1", "page": 1, "offset": 0, "shown": 0, "total": 3, "search_metadata": {}}


def card(n):
    return {
        "restaurant_id": str(1000 + n),
        "restaurant_name": f"Cafe {n}",
        "restaurant_url": f"https://www.zomato.com/testville/cafe-{n}/info",
        "city": "Testville",
        "cuisine": "Cafe",
        "rating": "4.0",
        "reviews_count": "2",
    }


def fake_extract_reviews(session, item, stop_check=None, on_page=None, **kwargs):
    """Two reviews on page 1; the second page repeats one review to test de-duplication."""
    on_page(1, [("r1", "Great coffee"), ("r2", "Nice view")], 2, 2)
    on_page(2, [("r2", "Nice view")], 2, 3)
    return "Great coffee, Nice view", 2, "complete"


class FakeZomato:
    """Patches every network call the pipeline makes."""

    def __init__(self, restaurants=3, details_error=None, reviews_status=None, backend=worker_services):
        def fake_discover(*args, **kwargs):
            items = [card(n) for n in range(1, restaurants + 1)]
            cb = kwargs.get("on_new_restaurant")
            if cb:
                for item in items:
                    cb(item)
            return items, restaurants

        def fake_reviews(*args, **kwargs):
            if reviews_status:
                return "", 0, reviews_status
            return fake_extract_reviews(*args, **kwargs)

        self.patches = [
            mock.patch.object(backend.client, "create_session", return_value=mock.Mock()),
            mock.patch.object(backend.client, "resolve_city", return_value=CITY),
            mock.patch.object(backend.client, "initial_search_context", return_value=SEARCH_STATE),
            mock.patch.object(backend.client, "discover_restaurants", side_effect=fake_discover),
            mock.patch.object(
                backend.client, "restaurant_details",
                side_effect=details_error,
                return_value={"address": "1 Main Road", "postal_code": "500001",
                              "mobile_number": "+910000000000", "opening_hours": "9am - 9pm",
                              "cuisine": "Cafe", "rating": "4.2"},
            ),
            mock.patch.object(backend.client, "extract_reviews", side_effect=fake_reviews),
        ]

    def __enter__(self):
        for p in self.patches:
            p.start()
        return self

    def __exit__(self, *exc):
        for p in self.patches:
            p.stop()


def drain_queue():
    """Execute queued jobs through the independent worker."""
    drain_worker_queue()


class QueueTests(WorkerDatabaseMixin, TestCase):
    def test_start_run_queues_one_discover_job(self):
        run = services.start_run("Testville")
        self.assertEqual(run.status, ScrapeRun.QUEUED)
        self.assertEqual(list(run.jobs.values_list("kind", "status")), [(Job.DISCOVER, Job.QUEUED)])

    def test_each_run_gets_a_unique_uuid(self):
        first = services.start_run("Testville")
        second = services.start_run("Testville")
        self.assertNotEqual(first.run_uuid, second.run_uuid)

    def test_locations_can_share_a_city_name(self):
        first = Location.objects.create(name="Darjeeling")
        second = Location.objects.create(name="Darjeeling")

        self.assertEqual(Location.objects.filter(name="Darjeeling").count(), 2)
        self.assertNotEqual(first.pk, second.pk)

    def test_each_discovery_creates_a_separate_location_for_the_same_city(self):
        first = services.start_run("Testville")
        with FakeZomato(restaurants=1):
            drain_queue()
        second = services.start_run("Testville")
        with FakeZomato(restaurants=1):
            drain_queue()

        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual(Location.objects.filter(name="Testville").count(), 2)
        self.assertNotEqual(first.location_id, second.location_id)

    def test_starting_a_new_city_cancels_the_active_run(self):
        first = services.start_run("Testville")
        second = services.start_run("Othertown")
        first.refresh_from_db()
        self.assertEqual(first.status, ScrapeRun.CANCELLED)
        self.assertTrue(first.cancel_requested)
        self.assertEqual(first.jobs.get().status, Job.CANCELLED)
        self.assertEqual(second.status, ScrapeRun.QUEUED)

    def test_fresh_start_clears_old_city_reviews_and_checkpoints(self):
        location = Location.objects.create(name="Darjeeling")
        restaurant = Restaurant.objects.create(
            location=location, city="Darjeeling",
            restaurant_url="https://www.zomato.com/darjeeling/old",
            review_status="complete", next_review_page=9, total_reviews=2,
            details_saved=True, reviews_count="2",
        )
        Review.objects.create(
            restaurant=restaurant, review_id="old-review",
            review_text="old", page=2, position=1,
        )
        ScrapeRun.objects.create(
            city_requested="Darjeeling", city="Darjeeling", location=location,
            status=ScrapeRun.COMPLETED,
        )

        services.start_run("Darjeeling", fresh=True)
        restaurant.refresh_from_db()

        self.assertEqual(restaurant.reviews.count(), 0)
        self.assertEqual(restaurant.review_status, "pending")
        self.assertEqual(restaurant.next_review_page, 2)
        self.assertEqual(restaurant.total_reviews, 0)
        self.assertFalse(restaurant.details_saved)
        self.assertEqual(restaurant.reviews_count, "")

    def test_discovery_assigns_request_id_and_restaurant_uuid(self):
        run = services.start_run("Testville")
        with FakeZomato(restaurants=1):
            drain_queue()

        restaurant = Restaurant.objects.get()
        self.assertEqual(restaurant.request_id, run.run_uuid)
        self.assertIsNotNone(restaurant.restaurant_uuid)

    def test_saved_reviews_carry_restaurant_uuid(self):
        restaurant = Restaurant.objects.create(
            city="Testville",
            restaurant_url="https://www.zomato.com/testville/x",
        )
        repository.save_review_page(
            repository.fetch_restaurant(restaurant.pk),
            2, [("r1", "Great")], 1, 3,
        )

        review = restaurant.reviews.get()
        self.assertEqual(review.restaurant_uuid, restaurant.restaurant_uuid)
        self.assertEqual(review.request_id, restaurant.request_id)

    def test_display_review_status_hides_partial_and_shows_completed_only_when_complete(self):
        restaurant = Restaurant(
            restaurant_url="https://www.zomato.com/testville/x",
            review_status="partial_no_new_reviews",
        )
        self.assertEqual(restaurant.display_review_status, "in_progress")
        restaurant.review_status = "complete"
        self.assertEqual(restaurant.display_review_status, "completed")

    def test_failed_job_stays_failed_without_automatic_retry(self):
        attempts = []

        def always_fails(*args, **kwargs):
            attempts.append(1)
            raise ValueError("boom")

        run = services.start_run("Testville")
        with FakeZomato(restaurants=1):
            with mock.patch.object(worker_services.client, "extract_reviews", side_effect=always_fails):
                drain_queue()

        self.assertEqual(len(attempts), 1)
        job = run.jobs.get(kind=Job.RESTAURANT)
        self.assertEqual(job.attempts, 1)
        self.assertEqual(job.status, Job.FAILED)
        run.refresh_from_db()
        self.assertEqual(run.jobs_failed, 1)
        self.assertEqual(run.status, ScrapeRun.COMPLETED)

    def test_job_without_saved_data_waits_for_manual_retry(self):
        run = services.start_run("Testville")
        with FakeZomato(restaurants=1):
            with mock.patch.object(
                worker_services.client, "restaurant_details", return_value={}
            ):
                with mock.patch.object(
                    worker_services.client, "extract_reviews", return_value=("", 0, "complete")
                ):
                    drain_queue()

        job = run.jobs.get(kind=Job.RESTAURANT)
        self.assertEqual(job.status, Job.FAILED)
        self.assertEqual(job.attempts, 1)
        self.assertIn("No usable details", job.error)

    def test_reviews_without_text_are_saved_as_no_text_and_counted(self):
        def extract_with_empty_text(*args, **kwargs):
            kwargs["on_page"](1, [("r1", ""), ("r2", "   ")], 2, 2)
            return "no text, no text", 2, "complete"

        run = services.start_run("Testville")
        with FakeZomato(restaurants=1):
            with mock.patch.object(worker_services.client, "extract_reviews", side_effect=extract_with_empty_text):
                drain_queue()

        job = run.jobs.get(kind=Job.RESTAURANT)
        self.assertEqual(job.status, Job.DONE)
        self.assertEqual(
            list(Review.objects.values_list("review_text", flat=True)),
            ["no text", "no text"],
        )
        run.refresh_from_db()
        self.assertEqual(run.reviews_saved, 2)
        self.assertEqual(run.reviews_completed, 1)


    def test_restaurant_failure_is_not_scheduled_for_later(self):
        with mock.patch.object(worker_services, "JOB_RETRY_DELAY", 600):
            run = services.start_run("Testville")

            with FakeZomato(restaurants=1):
                discover = run.jobs.get(kind=Job.DISCOVER)
                worker_services.execute_db_job(
                    discover.pk, worker_name="w1"
                )

                job = run.jobs.get(kind=Job.RESTAURANT)
                scraper_tasks.dispatch_pending_restaurants()

                with mock.patch.object(
                    worker_services.client,
                    "extract_reviews",
                    side_effect=ValueError("boom"),
                ):
                    worker_services.execute_db_job(
                        job.pk, worker_name="w2"
                    )

            job.refresh_from_db()

            self.assertEqual(job.status, Job.FAILED)
            self.assertEqual(job.attempts, 1)
            self.assertIsNone(job.retry_at)
            self.assertNotIn(mock.call(job.pk, delay=600), worker_queue.enqueue_job_id.call_args_list)

            self.assertFalse(
                worker_services.execute_db_job(
                    job.pk, worker_name="w2"
                )
            )

            job.refresh_from_db()
            self.assertEqual(job.attempts, 1)
            self.assertEqual(job.status, Job.FAILED)

    def test_review_auth_failure_marks_job_failed(self):
        run = services.start_run("Testville")
        with FakeZomato(restaurants=1, reviews_status="partial_401_403"):
            drain_queue()

        job = run.jobs.get(kind=Job.RESTAURANT)
        self.assertEqual(job.status, Job.FAILED)
        self.assertIn("rejected the session", job.error)
        self.assertEqual(Restaurant.objects.get().review_status, "failed")


    def test_worker_executes_requested_job_only_once(self):
        run = services.start_run("Testville")
        discover = run.jobs.get(kind=Job.DISCOVER)

        observed = []

        def inspect_running_job(job):
            discover.refresh_from_db()
            observed.append(
                (discover.status, discover.worker)
            )

        with mock.patch.object(
            worker_services,
            "discover_city",
            side_effect=inspect_running_job,
        ) as execute:
            self.assertTrue(
                worker_services.execute_db_job(
                    discover.pk, worker_name="w1"
                )
            )

            self.assertFalse(
                worker_services.execute_db_job(
                    discover.pk, worker_name="w2"
                )
            )

            execute.assert_called_once()

        self.assertEqual(observed, [(Job.RUNNING, "w1")])

        discover.refresh_from_db()
        self.assertEqual(discover.status, Job.DONE)



def drain_worker_queue():
    """Execute queued PostgreSQL jobs through the standalone worker."""
    for _ in range(1000):
        scraper_tasks.dispatch_pending_restaurants()
        job = Job.objects.filter(
            status=Job.QUEUED
        ).order_by("id").first()

        if job is None:
            return

        worker_services.execute_db_job(
            job.pk, worker_name="test-worker"
        )
        services.finish_run_if_done(job.run_id)

    raise AssertionError("Worker queue did not drain")


class PipelineTests(WorkerDatabaseMixin, TestCase):
    def test_initial_html_restaurants_use_existing_pending_job_callback(self):
        initial_cards = [{
            "type": "restaurant", "info": {"resId": n, "name": f"Initial {n}"},
            "cardAction": {"clickUrl": f"/testville/initial-{n}/info"},
        } for n in range(1, 10)]
        state = {**SEARCH_STATE, "offset": 9, "shown": 9, "total": 9,
                 "initial_cards": initial_cards, "search_metadata": {"hasMore": False}}
        run = services.start_run("Testville")
        with FakeZomato(), \
                mock.patch.object(worker_services.client, "initial_search_context", return_value=state), \
                mock.patch.object(worker_services.client, "discover_restaurants", side_effect=zomato_discovery.discover_restaurants), \
                mock.patch.object(zomato_discovery, "request_json") as request:
            self.assertTrue(worker_services.execute_db_job(run.jobs.get(kind=Job.DISCOVER).pk))
        request.assert_not_called()
        self.assertEqual(run.jobs.filter(kind=Job.RESTAURANT, status=Job.PENDING).count(), 9)
        self.assertEqual(Restaurant.objects.count(), 9)
        run.refresh_from_db()
        self.assertEqual((run.discovered, run.processing_target, run.status), (9, 9, ScrapeRun.PROCESSING))
        worker_queue.enqueue_job_id.assert_not_called()

    def test_full_run_saves_restaurants_reviews_and_completes(self):
        run = services.start_run("Testville")
        with FakeZomato(backend=worker_services, restaurants=3):
            drain_worker_queue()
        run.refresh_from_db()
        self.assertEqual(run.status, ScrapeRun.COMPLETED)
        self.assertEqual((run.discovered, run.processing_target, run.jobs_done), (3, 3, 3))
        self.assertEqual((run.details_passed, run.details_failed), (3, 0))
        self.assertEqual(run.reviews_completed, 3)
        self.assertEqual(Restaurant.objects.filter(details_saved=True).count(), 3)
        # The repeated review on page 2 must not create a duplicate row.
        self.assertEqual(Review.objects.count(), 6)
        self.assertEqual(run.reviews_saved, 6)
        self.assertFalse(Job.objects.exclude(status=Job.DONE).exists())

    def test_full_run_processes_all_discovered(self):
        run = services.start_run("Testville")
        with FakeZomato(backend=worker_services, restaurants=5):
            drain_worker_queue()
        run.refresh_from_db()
        self.assertEqual(run.discovered, 5)
        self.assertEqual(run.processing_target, 5)
        self.assertEqual(run.jobs_done, 5)
        self.assertEqual(run.status, ScrapeRun.COMPLETED)
        self.assertEqual(Restaurant.objects.filter(details_saved=True).count(), 5)

    def test_discovery_saves_each_restaurant_without_publishing(self):
        items = [card(n) for n in range(1, 4)]
        observed = []
        enqueued = []

        def fake_discover(*args, **kwargs):
            callback = kwargs["on_new_restaurant"]
            for item in items:
                callback(item)
                observed.append((
                    Job.objects.filter(kind=Job.RESTAURANT).count(),
                    sum(1 for kind, _ in enqueued if kind == Job.RESTAURANT),
                ))
            return items, len(items)

        with mock.patch.object(
            worker_queue, "enqueue_job_id",
            side_effect=lambda job_id, **kwargs: enqueued.append(
                (Job.objects.get(pk=job_id).kind, job_id)
            ),
        ), \
             mock.patch.object(worker_services.client, "create_session", return_value=mock.Mock()), \
             mock.patch.object(worker_services.client, "resolve_city", return_value=CITY), \
             mock.patch.object(worker_services.client, "initial_search_context", return_value=SEARCH_STATE), \
             mock.patch.object(worker_services.client, "discover_restaurants", side_effect=fake_discover):
            run = services.start_run("Testville")
            job = run.jobs.get(kind=Job.DISCOVER)
            worker_services.execute_db_job(
                job.pk, worker_name="w1"
            )

        run.refresh_from_db()
        self.assertEqual(observed, [(1, 0), (2, 0), (3, 0)])
        self.assertEqual(Job.objects.filter(kind=Job.RESTAURANT, status=Job.PENDING).count(), 3)
        self.assertEqual((run.discovered, run.processing_target, run.status), (3, 3, ScrapeRun.PROCESSING))

    def test_finish_run_waits_for_active_discovery_job(self):
        run = services.start_run("Testville")
        discover = run.jobs.get(kind=Job.DISCOVER)
        Job.objects.filter(pk=discover.pk).update(
            status=Job.RUNNING, worker="w1"
        )
        restaurant = Restaurant.objects.create(
            city="Testville", restaurant_url="https://example.invalid/guard/info"
        )
        Job.objects.create(
            run=run, kind=Job.RESTAURANT, restaurant=restaurant,
            status=Job.DONE, payload={},
        )
        ScrapeRun.objects.filter(pk=run.pk).update(
            status=ScrapeRun.PROCESSING, processing_target=1, jobs_done=1
        )

        services.finish_run_if_done(run.pk)
        run.refresh_from_db()
        self.assertEqual(run.status, ScrapeRun.PROCESSING)

        Job.objects.filter(pk=discover.pk).update(status=Job.DONE)
        services.finish_run_if_done(run.pk)
        run.refresh_from_db()
        self.assertEqual(run.status, ScrapeRun.COMPLETED)

    def test_details_auth_failure_marks_job_failed(self):
        run = services.start_run("Testville")
        with FakeZomato(backend=worker_services, restaurants=1, details_error=PermissionError("cookies expired")):
            drain_worker_queue()
        run.refresh_from_db()
        self.assertEqual((run.details_passed, run.details_failed, run.jobs_done, run.jobs_failed), (0, 1, 0, 1))
        job = run.jobs.get(kind=Job.RESTAURANT)
        self.assertEqual(job.status, Job.FAILED)
        self.assertIn("PermissionError", job.error)
        self.assertEqual(Restaurant.objects.get().review_status, "failed")

    def test_discovery_failure_marks_run_failed(self):
        run = services.start_run("Testville")
        with FakeZomato(backend=worker_services), mock.patch.object(
            worker_services.client, "resolve_city", side_effect=PermissionError("Zomato rejected the session"),
        ):
            drain_worker_queue()
        run.refresh_from_db()
        self.assertEqual(run.status, ScrapeRun.FAILED)
        self.assertIn("Zomato rejected the session", run.error)


class ViewTests(WorkerDatabaseMixin, TestCase):
    def make_active_run(self, status=Job.DONE):
        location = Location.objects.create(name="Busyville")
        run = ScrapeRun.objects.create(
            city_requested="Busyville", city="Busyville", location=location,
            status=ScrapeRun.PROCESSING,
        )
        Job.objects.create(run=run, kind=Job.DISCOVER, status=status)
        return run

    def test_home_page_and_start_form(self):
        self.assertEqual(self.client.get(reverse("home")).status_code, 200)
        response = self.client.post(reverse("home"), {"city": "Testville"})
        run = ScrapeRun.objects.get()
        self.assertRedirects(response, reverse("run_detail", args=[run.pk]))
        self.assertEqual(run.city_requested, "Testville")

    def test_stale_active_run_is_closed_and_not_shown_on_home(self):
        run = self.make_active_run()
        response = self.client.get(reverse("home"))
        run.refresh_from_db()
        self.assertEqual(run.status, ScrapeRun.COMPLETED)
        self.assertNotContains(response, "Active extraction")

    def test_active_run_with_queued_job_is_still_shown_on_home(self):
        run = self.make_active_run(status=Job.QUEUED)
        response = self.client.get(reverse("home"))
        self.assertContains(response, "Active extraction")
        self.assertContains(response, f"run #{run.pk}")

    def test_queue_dashboard_hides_stale_active_runs(self):
        run = self.make_active_run()
        response = self.client.get(reverse("queue_dashboard"))
        run.refresh_from_db()
        self.assertEqual(run.status, ScrapeRun.COMPLETED)
        self.assertNotContains(response, "Active runs")

    def test_done_job_with_reviews_shows_success_and_completed(self):
        run = services.start_run("Testville")
        restaurant = Restaurant.objects.create(
            city="Testville",
            restaurant_url="https://www.zomato.com/testville/x",
            review_status="partial_no_new_reviews",
            details_saved=True,
        )
        Job.objects.create(
            run=run, kind=Job.RESTAURANT, restaurant=restaurant, status=Job.DONE
        )
        Review.objects.create(
            restaurant=restaurant, review_id="r1", review_text="Great",
            page=2, position=1,
        )

        response = self.client.get(reverse("run_detail", args=[run.pk]))
        self.assertContains(response, 'badge b-done">success')
        self.assertContains(response, 'badge b-completed">completed')
        self.assertNotContains(response, 'badge b-in_progress">in_progress')

    def test_done_job_without_data_does_not_show_success(self):
        run = services.start_run("Testville")
        restaurant = Restaurant.objects.create(
            city="Testville",
            restaurant_url="https://www.zomato.com/testville/x",
            review_status="partial_401_403",
        )
        Job.objects.create(
            run=run, kind=Job.RESTAURANT, restaurant=restaurant, status=Job.DONE
        )

        response = self.client.get(reverse("run_detail", args=[run.pk]))
        self.assertNotContains(response, 'badge b-done">success')
        self.assertContains(response, 'badge b-queued">Queue')
        self.assertContains(response, 'badge b-in_progress">in_progress')

    def test_failed_job_shows_failed_in_jobs_and_reviews(self):
        run = services.start_run("Testville")
        restaurant = Restaurant.objects.create(
            city="Testville",
            restaurant_url="https://www.zomato.com/testville/x",
            review_status="failed",
        )
        Job.objects.create(
            run=run,
            kind=Job.RESTAURANT,
            restaurant=restaurant,
            status=Job.FAILED,
        )

        response = self.client.get(reverse("run_detail", args=[run.pk]))
        self.assertEqual(
            response.content.decode().count('badge b-failed">failed'), 2
        )

    def test_queued_job_shows_queue_and_review_stays_in_progress(self):
        run = services.start_run("Testville")
        restaurant = Restaurant.objects.create(
            city="Testville",
            restaurant_url="https://www.zomato.com/testville/x",
            review_status="pending",
        )
        Job.objects.create(run=run, kind=Job.RESTAURANT, restaurant=restaurant)

        response = self.client.get(reverse("run_detail", args=[run.pk]))
        self.assertContains(response, 'badge b-queued">Queue')
        self.assertContains(response, 'badge b-in_progress">in_progress')

    def test_running_job_shows_running(self):
        run = services.start_run("Testville")
        restaurant = Restaurant.objects.create(
            city="Testville",
            restaurant_url="https://www.zomato.com/testville/x",
            review_status="in_progress",
        )
        Job.objects.create(
            run=run, kind=Job.RESTAURANT, restaurant=restaurant, status=Job.RUNNING
        )

        response = self.client.get(reverse("run_detail", args=[run.pk]))
        self.assertContains(response, 'badge b-running">Running')

    def test_restaurant_apis_expose_zomato_id(self):
        location = Location.objects.create(name="Busyville")
        Restaurant.objects.create(
            location=location, city="Busyville", restaurant_id="98765",
            restaurant_name="Zomato Cafe",
            restaurant_url="https://www.zomato.com/busyville/zomato-cafe",
            details_saved=True,
        )

        by_location = self.client.get(reverse("api_location_restaurants", args=[location.pk]))
        all_restaurants = self.client.get(reverse("api_restaurants"))

        self.assertEqual(by_location.json()[0]["zomato_restaurant_id"], "98765")
        self.assertEqual(all_restaurants.json()[0]["zomato_restaurant_id"], "98765")

    def test_run_page_and_csv_after_a_run(self):
        run = services.start_run("Testville")
        with FakeZomato(restaurants=2):
            drain_queue()
        self.assertContains(self.client.get(reverse("run_detail", args=[run.pk])), "Cafe 1")
        csv_text = self.client.get(reverse("run_csv", args=[run.pk])).content.decode("utf-8-sig")
        lines = csv_text.strip().splitlines()
        self.assertTrue(lines[0].startswith("request_id,restaurant_uuid,restaurant_id,restaurant_name"))
        self.assertEqual(len(lines), 3)
        self.assertIn("Great coffee | Nice view", csv_text)


class ZomatoClientTests(TestCase):
    def test_siripuram_request_plan_uses_subzone_page(self):
        plan = zomato_location.location_request_plan("Siripuram, Visakhapatnam")
        self.assertEqual(plan["city_query"], "Visakhapatnam")
        self.assertEqual(plan["page_path"], "/visakhapatnam/siripuram-restaurants")
        self.assertEqual(plan["display_title"], "Siripuram, Visakhapatnam")

    def test_initial_search_context_uses_saved_page_path(self):
        path = "/visakhapatnam/siripuram-restaurants"
        state = {
            "pages": {
                "current": {"pageUrl": path},
                "search": {
                    path: {
                        "sections": {
                            "SECTION_SEARCH_META_INFO": {
                                "searchMetaData": {
                                    "totalResults": 2470,
                                    "postbackParams": json.dumps({
                                        "search_id": "s1",
                                        "solr_offset": 33,
                                        "page": 3,
                                    }),
                                }
                            }
                        }
                    }
                },
            },
            "location": {
                "currentLocation": {
                    "entityId": 82472,
                    "entityType": "subzone",
                    "cityId": 28,
                    "cityName": "Visakhapatnam",
                    "displayTitle": "Siripuram, Visakhapatnam",
                }
            },
        }
        html = (
            "<script>window.__PRELOADED_STATE__ = JSON.parse("
            + json.dumps(json.dumps(state, separators=(",", ":")))
            + ");</script>"
        )
        response = mock.Mock(status_code=200, text=html)
        response.raise_for_status.return_value = None
        session = mock.Mock()
        session.headers = {}
        session.cookies = mock.Mock()
        session.get.return_value = response
        city = {
            "city_name": "Visakhapatnam",
            "city_id": 28,
            "page_path": "/visakhapatnam/siripuram-restaurants",
        }

        state = zomato_discovery.initial_search_context(session, city)

        self.assertEqual(state["search_id"], "s1")
        self.assertEqual(state["page"], 3)
        self.assertEqual(state["total"], 2470)
        self.assertEqual(city["entity_id"], 82472)
        self.assertEqual(city["entity_type"], "subzone")
        self.assertIn("/visakhapatnam/siripuram-restaurants", session.get.call_args.args[0])

    def test_request_json_reports_retryable_html_response(self):
        response = requests.Response()
        response.status_code = 503
        response._content = b"<html><body>Service Unavailable</body></html>"
        response.headers["Content-Type"] = "text/html; charset=utf-8"
        session = mock.Mock()
        session.request.return_value = response

        with mock.patch.object(zomato_http, "save_bad_response", return_value="saved.html"):
            with self.assertRaisesRegex(requests.HTTPError, "HTTP 503.*saved.html"):
                zomato_http.request_json(session, "POST", "https://www.zomato.com/webroutes/search/home", status_retries=0)


class PartialProgressTests(WorkerDatabaseMixin, TestCase):
    def test_auth_refresh_never_prompts_for_input(self):
        session = mock.Mock()
        session.headers = {}
        cookies = "session=abc; csrf=token"

        with mock.patch("builtins.input", side_effect=AssertionError("input() must not be called")):
            with mock.patch.object(zomato_session, "load_cookie_file", return_value=(cookies, "token")):
                zomato_session.refresh_session_cookies(session)

        self.assertEqual(session.headers["x-zomato-csrft"], "token")
        self.assertEqual(session.cookies.update.call_args.args[0]["session"], "abc")

    def test_extract_reviews_marks_partial_when_a_later_page_is_rejected(self):
        first_page = {
            "page_data": {"sections": {"SECTION_REVIEWS": {
                "pageReviewsText": "1 to 5 of 25 reviews",
                "currentPage": 1,
                "numberOfPages": 5,
                "entities": [{"entity_ids": ["r1"]}],
            }}},
            "entities": {"REVIEWS": {"r1": {"reviewText": "Great food"}}},
        }
        item = {"restaurant_id": "1", "restaurant_url": "https://www.zomato.com/testville/cafe-1"}

        def fake_request_json(session, method, url, **kwargs):
            if url == zomato_reviews.REVIEWS_URL:
                raise PermissionError("HTTP 401")
            return first_page

        with mock.patch.object(zomato_reviews, "get_page", return_value=first_page), \
             mock.patch.object(zomato_reviews, "request_json", side_effect=fake_request_json):
            with mock.patch.object(zomato_reviews, "refresh_session_cookies") as refresh:
                with mock.patch.object(zomato_reviews, "write_reviews_auth_diagnostic", return_value="auth.json"):
                    texts, total, status = zomato_reviews.extract_reviews(mock.Mock(), item)

        self.assertEqual(status, "partial_401_403")
        self.assertEqual(texts, "Great food")
        self.assertEqual(total, 25)
        refresh.assert_called_once()

    def test_partial_401_403_fails_the_job(self):
        run = services.start_run("Testville")
        with FakeZomato(restaurants=1):
            with mock.patch.object(
                worker_services.client, "extract_reviews",
                return_value=("first 25 reviews", 6732, "partial_401_403"),
            ):
                drain_queue()

        run.refresh_from_db()
        self.assertEqual((run.jobs_done, run.jobs_failed, run.processing_target), (0, 1, 1))
        self.assertEqual(run.reviews_failed, 1)
        job = run.jobs.get(kind=Job.RESTAURANT)
        self.assertEqual(job.status, Job.FAILED)
        self.assertEqual(Restaurant.objects.get().review_status, "failed")

    def test_review_exception_is_saved_on_the_failed_job(self):
        run = services.start_run("Testville")
        with FakeZomato(restaurants=1):
            with mock.patch.object(
                worker_services.client, "extract_reviews", side_effect=ValueError("bad payload")
            ):
                drain_queue()

        job = run.jobs.get(kind=Job.RESTAURANT)
        self.assertEqual(job.status, Job.FAILED)
        self.assertEqual(job.error, "ValueError: bad payload")
        self.assertEqual(job.attempts, 1)
        self.assertEqual(Restaurant.objects.get().review_status, "failed")


class ReviewAuthTests(TestCase):
    """Session/auth handling for deep review pagination (pages 6+)."""

    def make_session(self, csrf="token"):
        session = mock.Mock()
        session.headers = {}
        session.cookies = {"csrf": csrf, "zat": "z1", "ttaz": "4102444800"}
        return session

    def review_page(self, page, total=30, pages=6):
        ids = [100 + (page - 1) * 5 + i for i in range(5)]
        return {
            "page_data": {"sections": {"SECTION_REVIEWS": {
                "pageReviewsText": f"Showing {(page - 1) * 5 + 1}-{page * 5} of {total} reviews",
                "currentPage": page,
                "numberOfPages": pages,
                "entities": [{"entity_type": "REVIEWS", "entity_ids": ids}],
            }}},
            "entities": {"REVIEWS": {str(i): {"reviewText": f"review {i}"} for i in ids}},
        }

    def test_sync_csrf_header_aligns_header_with_live_cookie(self):
        session = self.make_session(csrf="fresh")
        session.headers["x-zomato-csrft"] = "stale"

        self.assertTrue(zomato_session.sync_csrf_header(session))
        self.assertEqual(session.headers["x-zomato-csrft"], "fresh")

    def test_sync_csrf_header_ignores_non_string_cookies(self):
        session = mock.Mock()
        session.headers = {}
        session.cookies = mock.Mock()

        self.assertFalse(zomato_session.sync_csrf_header(session))
        self.assertEqual(session.headers, {})

    def test_sync_csrf_header_with_duplicate_csrf_cookies(self):
        jar = requests.cookies.RequestsCookieJar()
        jar.set("csrf", "one", domain="www.zomato.com", path="/")
        jar.set("csrf", "two", domain=".zomato.com", path="/")
        session = mock.Mock()
        session.headers = {}
        session.cookies = jar

        self.assertTrue(zomato_session.sync_csrf_header(session))
        self.assertIn(session.headers["x-zomato-csrft"], ("one", "two"))

    def test_connection_drop_is_retried(self):
        session = self.make_session()
        response = mock.Mock(status_code=200)
        response.json.return_value = {"ok": True}
        response.raise_for_status.return_value = None
        with mock.patch.object(
            zomato_http, "_throttled_request",
            side_effect=[requests.ConnectionError("dropped"), response],
        ) as request:
            with mock.patch.object(zomato_http.time, "sleep"):
                data = zomato_http.request_json(
                    session, "GET", "https://www.zomato.com/webroutes/getPage",
                    status_retries=1, status_retry_delay=1,
                )

        self.assertEqual(data, {"ok": True})
        self.assertEqual(request.call_count, 2)

    def test_request_json_syncs_csrf_before_sending(self):
        session = self.make_session(csrf="cookie-token")
        session.headers["x-zomato-csrft"] = "stale"
        response = mock.Mock(status_code=200)
        response.json.return_value = {"ok": True}
        response.raise_for_status.return_value = None
        session.request.return_value = response

        zomato_http.request_json(session, "GET", "https://www.zomato.com/webroutes/reviews/loadMore")

        self.assertEqual(session.headers["x-zomato-csrft"], "cookie-token")

    def test_create_session_prefers_csrf_cookie_and_sets_browser_headers(self):
        header = "PHPSESSID=s; csrf=cookie-token; zat=z; ttaz=4102444800"
        with mock.patch.object(zomato_session, "load_cookie_file", return_value=(header, "stale-line-token")):
            session = zomato_session.create_session()

        self.assertEqual(session.headers["x-zomato-csrft"], "cookie-token")
        self.assertEqual(session.cookies.get("zat"), "z")
        for key in ("priority", "sec-ch-ua", "sec-fetch-dest", "sec-fetch-mode", "sec-fetch-site"):
            self.assertIn(key, session.headers)

    def test_refresh_replaces_session_cookies_with_file_values(self):
        session = requests.Session()
        session.cookies.set("AWSALBTG", "rotated", domain="www.zomato.com", path="/")
        header = "session=abc; csrf=newtoken; zat=z2; ttaz=4102444800"

        with mock.patch.object(zomato_session, "load_cookie_file", return_value=(header, "")):
            zomato_session.refresh_session_cookies(session)

        self.assertIsNone(session.cookies.get("AWSALBTG"))
        self.assertEqual(session.cookies.get("zat"), "z2")
        self.assertEqual(session.headers["x-zomato-csrft"], "newtoken")

    def test_repeated_auth_failure_with_unchanged_cookies_stops_early(self):
        session = self.make_session(csrf="same")
        denied = mock.Mock(status_code=401)
        cookie_header = "csrf=same; zat=z1; ttaz=4102444800"
        with mock.patch.object(
            zomato_http, "_request_with_network_retries", return_value=denied
        ) as request, mock.patch.object(
            zomato_session, "load_cookie_file", return_value=(cookie_header, "")
        ):
            with self.assertRaises(PermissionError) as caught:
                zomato_http.request_json(
                    session, "GET", "https://www.zomato.com/webroutes/getPage",
                    auth_retries=4, auth_retry_delay=0,
                )

        self.assertEqual(request.call_count, 2)
        self.assertIn("fresh", str(caught.exception))

    def test_auth_diagnostic_redacts_cookie_values(self):
        class Headers(dict):
            def getlist(self, key):
                return [self[key]] if key in self else []

        response = mock.Mock(status_code=401, text="login required body")
        response.headers = Headers({
            "Content-Type": "application/json",
            "Set-Cookie": "zat=SUPERSECRETVALUE; Path=/",
        })
        with tempfile.TemporaryDirectory() as tmpdir:
            path = os.path.join(tmpdir, "diag.json")
            with mock.patch.object(zomato_reviews, "REVIEW_AUTH_DIAGNOSTIC_FILE", path):
                zomato_reviews.write_reviews_auth_diagnostic(
                    6, self.make_session(), response=response,
                    error=PermissionError("HTTP 401"),
                )
            content = Path(path).read_text(encoding="utf-8")

        self.assertNotIn("SUPERSECRETVALUE", content)
        self.assertIn("zat", content)
        self.assertIn("csrf_header_matches_cookie", content)

    def test_initial_review_page_auth_failure_is_reported_as_partial(self):
        item = {
            "restaurant_id": "20876461",
            "restaurant_url": "https://www.zomato.com/hyderabad/x/reviews",
        }
        with mock.patch.object(zomato_reviews, "get_page", side_effect=PermissionError("HTTP 403")):
            with mock.patch.object(
                zomato_reviews, "write_reviews_auth_diagnostic", return_value="auth.json"
            ) as diagnostic:
                texts, total, status = zomato_reviews.extract_reviews(
                    self.make_session(), item
                )

        self.assertEqual((texts, total, status), ("", 0, "partial_401_403"))
        diagnostic.assert_called_once()

    def test_page_six_auth_failure_retries_once_and_reports_checkpoint(self):
        item = {
            "restaurant_id": "20876461",
            "restaurant_url": "https://www.zomato.com/hyderabad/x/reviews",
        }
        saved = []

        def on_page(page, items, total, next_page):
            saved.append((page, len(items), next_page))
            return len(saved) * 5

        with mock.patch.object(zomato_reviews, "get_page", return_value=self.review_page(1)):
            with mock.patch.object(zomato_reviews, "request_json", side_effect=PermissionError("HTTP 401")):
                with mock.patch.object(zomato_reviews, "refresh_session_cookies") as refresh:
                    with mock.patch.object(zomato_reviews, "write_reviews_auth_diagnostic", return_value="auth.json"):
                        with mock.patch.object(zomato_reviews, "REVIEW_PAGE_DELAY", 0):
                            texts, total, status = zomato_reviews.extract_reviews(
                                self.make_session(), item, on_page=on_page
                            )

        self.assertEqual(status, "partial_401_403")
        self.assertEqual(total, 30)
        self.assertEqual(len(texts.split(", ")), 5)
        self.assertEqual(saved, [(1, 5, 2)])
        refresh.assert_called_once()

    def test_successful_auth_retry_continues_pagination(self):
        item = {
            "restaurant_id": "20876461",
            "restaurant_url": "https://www.zomato.com/hyderabad/x/reviews",
        }
        requested = []

        def fake_request_json(session, method, url, **kwargs):
            page = int(kwargs["params"]["page"])
            requested.append(page)
            if page == 2 and requested.count(2) == 1:
                raise PermissionError("HTTP 401")
            return self.review_page(page, total=10, pages=2)

        saved = []

        def on_page(page, items, total, next_page):
            saved.append(page)
            return len(saved) * 5

        first = self.review_page(1, total=10, pages=2)
        with mock.patch.object(zomato_reviews, "get_page", return_value=first):
            with mock.patch.object(zomato_reviews, "request_json", side_effect=fake_request_json):
                with mock.patch.object(zomato_reviews, "refresh_session_cookies", return_value=True):
                    with mock.patch.object(zomato_reviews, "write_reviews_auth_diagnostic", return_value="auth.json"):
                        with mock.patch.object(zomato_reviews, "REVIEW_PAGE_DELAY", 0):
                            texts, total, status = zomato_reviews.extract_reviews(
                                self.make_session(), item, on_page=on_page
                            )

        self.assertEqual(status, "complete")
        self.assertEqual(total, 10)
        self.assertEqual(requested, [2, 2])
        self.assertEqual(saved, [1, 2])
        self.assertEqual(len(texts.split(", ")), 10)

    def test_resume_from_page_six_does_not_replay_earlier_pages(self):
        item = {
            "restaurant_id": "20876461",
            "restaurant_url": "https://www.zomato.com/hyderabad/x/reviews",
        }
        saved = []

        def on_page(page, items, total, next_page):
            saved.append((page, next_page))
            return 25 + len(saved) * 5

        with mock.patch.object(zomato_reviews, "get_page", return_value=self.review_page(1)):
            with mock.patch.object(zomato_reviews, "request_json", return_value=self.review_page(6)) as request:
                with mock.patch.object(zomato_reviews, "REVIEW_PAGE_DELAY", 0):
                    _texts, total, status = zomato_reviews.extract_reviews(
                        self.make_session(), item, start_page=6,
                        already_saved_count=25, on_page=on_page,
                    )

        self.assertEqual(status, "complete")
        self.assertEqual(total, 30)
        self.assertEqual(request.call_args.kwargs["params"]["page"], "6")
        self.assertEqual(saved, [(6, 7)])

    def test_stale_checkpoint_ahead_of_saved_reviews_restarts_from_page_two(self):
        item = {
            "restaurant_id": "20876461",
            "restaurant_url": "https://www.zomato.com/hyderabad/x/reviews",
        }

        saved_counts = iter([5])

        with mock.patch.object(
            zomato_reviews, "get_page", return_value=self.review_page(1, total=2, pages=1)
        ):
            with mock.patch.object(
                zomato_reviews, "request_json", return_value=self.review_page(2, total=2, pages=1)
            ) as request:
                with mock.patch.object(zomato_reviews, "REVIEW_PAGE_DELAY", 0):
                    _texts, total, status = zomato_reviews.extract_reviews(
                        self.make_session(), item, start_page=11,
                        already_saved_count=1, on_page=lambda *_: next(saved_counts),
                    )

        self.assertEqual(total, 2)
        self.assertEqual(status, "complete")
        self.assertEqual(request.call_args.kwargs["params"]["page"], "2")


class ReviewPaginationTests(TestCase):
    """Zomato sometimes returns duplicate or empty loadMore pages mid-run."""

    def make_payload(self, page, ids, total, pages=10, has_more=None):
        section = {
            "pageReviewsText": f"Showing {(page - 1) * 5 + 1}-{page * 5} of {total} reviews",
            "currentPage": page,
            "numberOfPages": pages,
            "entities": [{"entity_type": "REVIEWS", "entity_ids": ids}],
        }
        if has_more is not None:
            section["hasMore"] = has_more
        return {
            "page_data": {"sections": {"SECTION_REVIEWS": section}},
            "entities": {"REVIEWS": {str(i): {"reviewText": f"review {i}"} for i in ids}},
        }

    def test_duplicate_only_page_is_skipped_and_pagination_continues(self):
        item = {
            "restaurant_id": "21274736",
            "restaurant_url": "https://www.zomato.com/testville/x/reviews",
        }
        first_ids = [100, 101, 102, 103, 104]
        pages = {
            2: self.make_payload(2, first_ids, 20),
            3: self.make_payload(3, [110, 111, 112, 113, 114], 20),
            4: self.make_payload(4, [115, 116, 117, 118, 119], 20),
            5: self.make_payload(5, [120, 121, 122, 123, 124], 20),
        }
        requested = []

        def fake_request_json(session, method, url, **kwargs):
            page = int(kwargs["params"]["page"])
            requested.append(page)
            return pages[page]

        seen = set()
        checkpoints = []

        def on_page(page, items, total, next_page):
            seen.update(review_id for review_id, _ in items)
            checkpoints.append((page, next_page))
            return len(seen)

        with mock.patch.object(
            zomato_reviews, "get_page", return_value=self.make_payload(1, first_ids, 20)
        ):
            with mock.patch.object(zomato_reviews, "request_json", side_effect=fake_request_json):
                with mock.patch.object(zomato_reviews, "REVIEW_PAGE_DELAY", 0):
                    texts, total, status = zomato_reviews.extract_reviews(
                        mock.Mock(), item, on_page=on_page
                    )

        self.assertEqual(status, "complete")
        self.assertEqual(total, 20)
        self.assertEqual(requested, [2, 3, 4, 5])
        self.assertEqual(checkpoints, [(1, 2), (2, 3), (3, 4), (4, 5), (5, 6)])
        self.assertEqual(len(texts.split(", ")), 20)

    def test_persistent_duplicate_pages_end_as_partial_no_new_reviews(self):
        item = {
            "restaurant_id": "21274736",
            "restaurant_url": "https://www.zomato.com/testville/x/reviews",
        }
        first_ids = [100, 101, 102, 103, 104]
        requested = []

        def fake_request_json(session, method, url, **kwargs):
            page = int(kwargs["params"]["page"])
            requested.append(page)
            return self.make_payload(page, first_ids, 20)

        with mock.patch.object(
            zomato_reviews, "get_page", return_value=self.make_payload(1, first_ids, 20)
        ):
            with mock.patch.object(zomato_reviews, "request_json", side_effect=fake_request_json):
                with mock.patch.object(zomato_reviews, "REVIEW_PAGE_DELAY", 0):
                    _texts, _total, status = zomato_reviews.extract_reviews(
                        mock.Mock(), item, on_page=lambda page, items, total, next_page: 5
                    )

        self.assertEqual(status, "partial_no_new_reviews")
        self.assertEqual(requested, [2, 3, 4, 5])

    def test_no_reported_total_and_no_new_reviews_is_complete(self):
        item = {
            "restaurant_id": "21274736",
            "restaurant_url": "https://www.zomato.com/testville/x/reviews",
        }
        first_ids = [100, 101, 102, 103, 104]
        with mock.patch.object(
            zomato_reviews, "get_page", return_value=self.make_payload(1, first_ids, 0)
        ):
            with mock.patch.object(
                zomato_reviews, "request_json",
                return_value=self.make_payload(2, first_ids, 0),
            ):
                with mock.patch.object(zomato_reviews, "REVIEW_PAGE_DELAY", 0):
                    _texts, total, status = zomato_reviews.extract_reviews(
                        mock.Mock(), item, on_page=lambda page, items, total, next_page: 5
                    )

        self.assertEqual((total, status), (0, "complete"))

    def test_has_more_false_stops_without_skipping_ahead(self):
        item = {
            "restaurant_id": "21274736",
            "restaurant_url": "https://www.zomato.com/testville/x/reviews",
        }
        first_ids = [100, 101, 102, 103, 104]
        requested = []

        def fake_request_json(session, method, url, **kwargs):
            page = int(kwargs["params"]["page"])
            requested.append(page)
            return self.make_payload(2, first_ids, 20, has_more=False)

        with mock.patch.object(
            zomato_reviews, "get_page", return_value=self.make_payload(1, first_ids, 20)
        ):
            with mock.patch.object(zomato_reviews, "request_json", side_effect=fake_request_json):
                with mock.patch.object(zomato_reviews, "REVIEW_PAGE_DELAY", 0):
                    _texts, _total, status = zomato_reviews.extract_reviews(
                        mock.Mock(), item, on_page=lambda page, items, total, next_page: 5
                    )

        self.assertEqual(status, "partial_or_text_unavailable")
        self.assertEqual(requested, [2])


class DiscoveryParsingTests(TestCase):
    def test_nested_zomato_restaurant_id_is_parsed(self):
        card = {
            "info": {
                "identifier": {"resId": 321},
                "name": "Nested Cafe",
                "url": "/testville/nested-cafe",
            }
        }

        item = zomato_discovery.card_to_restaurant(card, "Testville")

        self.assertEqual(item["restaurant_id"], "321")

    def test_nested_card_rating_and_review_count_are_parsed(self):
        card = {
            "info": {
                "resId": 123,
                "name": "Test Cafe",
                "url": "/testville/test-cafe",
                "cuisine": ["Cafe"],
            },
            "aggregateRating": {"ratingValue": "4.3"},
            "ratingCount": {"count": "128"},
        }

        item = zomato_discovery.card_to_restaurant(card, "Testville")

        self.assertEqual(item["rating"], "4.3")
        self.assertEqual(item["reviews_count"], "128")

    def test_zomato_card_rating_dict_and_votes_are_parsed(self):
        card = {
            "info": {
                "resId": 124,
                "name": "Real Shape Cafe",
                "url": "/testville/real-shape-cafe",
                "rating": {
                    "aggregate_rating": "4.6",
                    "rating_text": "4.6",
                    "votes": "17",
                },
                "ratingNew": {
                    "ratings": {"DINING": {"rating": "", "reviewCount": "0"}}
                },
            }
        }

        item = zomato_discovery.card_to_restaurant(card, "Testville")

        self.assertEqual(item["rating"], "4.6")
        self.assertEqual(item["reviews_count"], "17")

    def test_not_rated_card_shows_not_rated_instead_of_zero(self):
        card = {
            "info": {
                "resId": 125,
                "name": "Unrated Cafe",
                "url": "/testville/unrated-cafe",
                "rating": {
                    "aggregate_rating": 0,
                    "rating_text": "-",
                    "rating_subtitle": "Not rated",
                    "votes": 0,
                },
            }
        }

        item = zomato_discovery.card_to_restaurant(card, "Testville")

        self.assertEqual(item["rating"], "Not rated")
        self.assertEqual(item["reviews_count"], "0")


class SlackNotificationTests(TestCase):
    WEBHOOK = "https://hooks.slack.com/services/test"

    def processing_run(self):
        return ScrapeRun.objects.create(
            city_requested="Testville", city="Testville",
            status=ScrapeRun.PROCESSING, processing_target=1, jobs_done=1,
            reviews_saved=10, reviews_completed=2, reviews_no_reviews=1, reviews_partial=1,
        )

    @mock.patch.object(scraper_notifications, "SLACK_WEBHOOK_URL", WEBHOOK)
    def test_completion_posts_slack_notification(self):
        run = self.processing_run()
        with mock.patch("scraper.notifications.requests.post") as post:
            services.finish_run_if_done(run.pk)
        post.assert_called_once()
        args, kwargs = post.call_args
        self.assertEqual(args[0], self.WEBHOOK)
        text = kwargs["json"]["text"]
        self.assertIn("Testville", text)
        self.assertIn(f"run #{run.pk}", text)
        self.assertIn("Restaurants processed: 1", text)
        self.assertIn("Reviews saved: 10 (complete: 2, none: 1, partial: 1)", text)
        run.refresh_from_db()
        self.assertEqual(run.status, ScrapeRun.COMPLETED)

    @mock.patch.object(scraper_notifications, "SLACK_WEBHOOK_URL", WEBHOOK)
    def test_repeated_completion_check_does_not_notify_twice(self):
        run = self.processing_run()
        with mock.patch("scraper.notifications.requests.post") as post:
            services.finish_run_if_done(run.pk)
            services.finish_run_if_done(run.pk)
        post.assert_called_once()

    @mock.patch.object(scraper_notifications, "SLACK_WEBHOOK_URL", "")
    def test_missing_webhook_skips_notification(self):
        run = self.processing_run()
        with mock.patch("scraper.notifications.requests.post") as post:
            services.finish_run_if_done(run.pk)
        post.assert_not_called()
        run.refresh_from_db()
        self.assertEqual(run.status, ScrapeRun.COMPLETED)

    @mock.patch.object(scraper_notifications, "SLACK_WEBHOOK_URL", WEBHOOK)
    def test_slack_error_does_not_fail_run_completion(self):
        run = self.processing_run()
        with mock.patch(
            "scraper.notifications.requests.post", side_effect=requests.ConnectionError("down")
        ):
            services.finish_run_if_done(run.pk)
        run.refresh_from_db()
        self.assertEqual(run.status, ScrapeRun.COMPLETED)


class FailedRestaurantsAdminTests(TestCase):
    def setUp(self):
        get_user_model().objects.create_superuser("admin", "admin@example.com", "password")
        self.client.post(
            reverse("admin:login"),
            {"username": "admin", "password": "password"},
        )

    def test_admin_lists_failed_first_attempts_with_retry_status(self):
        run = ScrapeRun.objects.create(city_requested="Testville")
        restaurants = [
            Restaurant.objects.create(
                city="Testville", restaurant_id=str(9000 + n),
                restaurant_url=f"https://example.invalid/failed-{n}/info",
            )
            for n in range(4)
        ]
        for restaurant, status, attempts, error in [
            (restaurants[0], Job.DONE, 1, "ValueError: first try failed"),
            (restaurants[1], Job.DONE, 2, "ValueError: second try failed"),
            (restaurants[2], Job.FAILED, 4, "ValueError: still failing"),
            (restaurants[3], Job.DONE, 0, ""),
        ]:
            Job.objects.create(
                run=run, kind=Job.RESTAURANT, restaurant=restaurant,
                status=status, attempts=attempts, error=error,
            )

        response = self.client.get(reverse("admin:scraper_scraperun_failedrestaurants"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "failed_restaurants")
        self.assertContains(response, "Zomato ID")
        self.assertContains(response, "9002")
        self.assertNotContains(response, "success in 1")
        self.assertNotContains(response, "success in 2")
        self.assertContains(response, "failed")
        self.assertNotContains(response, "https://example.invalid/failed-3/info")

    def test_failed_restaurants_is_a_real_admin_collection(self):
        run = ScrapeRun.objects.create(city_requested="Testville")
        restaurant = Restaurant.objects.create(
            city="Testville", restaurant_name="Retry Cafe",
            restaurant_url="https://example.invalid/admin-collection/info",
        )
        Job.objects.create(
            run=run, kind=Job.RESTAURANT, restaurant=restaurant,
            status=Job.FAILED, attempts=4, error="ValueError: still failing",
        )

        response = self.client.get(reverse("admin:scraper_failedrestaurant_changelist"), follow=True)
        index = self.client.get(reverse("admin:index"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Failed restaurants")
        self.assertContains(response, "Retry Cafe")
        self.assertContains(index, "Failed restaurants")
        html = index.content.decode()
        self.assertLess(
            html.index("Reviews — all review text"),
            html.index("Failed restaurants — first-attempt failures"),
        )
        self.assertNotContains(response, "Retry now")

    def test_failed_restaurants_is_under_reviews_on_admin_pages(self):
        dashboard = self.client.get("/admin/")
        app_index = self.client.get("/admin/scraper/")

        self.assertEqual(app_index.status_code, 200)
        app_html = app_index.content.decode()
        self.assertIn(">Failed restaurants</a>", app_html)
        self.assertLess(app_html.index(">Reviews</a>"), app_html.index(">Failed restaurants</a>"))
        self.assertLess(app_html.index(">Failed restaurants</a>"), app_html.index(">Scrape runs</a>"))

        dashboard_html = dashboard.content.decode()
        self.assertIn("Failed restaurants — first-attempt failures", dashboard_html)
        self.assertLess(
            dashboard_html.index("Reviews — all review text"),
            dashboard_html.index("Failed restaurants — first-attempt failures"),
        )

    def test_job_collection_removed_and_fields_live_under_restaurant(self):
        run = ScrapeRun.objects.create(city_requested="Testville")
        restaurant = Restaurant.objects.create(
            city="Testville", restaurant_url="https://example.invalid/job-inline/info"
        )
        Job.objects.create(
            run=run, kind=Job.RESTAURANT, restaurant=restaurant,
            status=Job.DONE, attempts=2, error="ValueError: retry failed",
        )

        response = self.client.get(reverse("admin:scraper_restaurant_change", args=[restaurant.pk]))
        self.assertEqual(response.status_code, 200)
        for field in ("attempts", "retry_at", "stage", "worker", "error", "started_at", "finished_at"):
            self.assertContains(response, field)
        self.assertContains(response, "ValueError: retry failed")

        index = self.client.get(reverse("admin:index"))
        self.assertNotContains(index, "Jobs — queue status")
        self.assertEqual(self.client.get("/admin/scraper/job/").status_code, 404)


class ReviewDisplayTests(TestCase):
    def test_empty_review_text_is_shown_as_no_text(self):
        restaurant = Restaurant.objects.create(
            city="Testville", restaurant_url="https://example.invalid/no-text/info"
        )
        Review.objects.create(
            restaurant=restaurant, review_id="r1", review_text="", page=1, position=0
        )

        response = self.client.get(reverse("restaurant_detail", args=[restaurant.pk]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Reviews (1)")
        self.assertContains(response, "no text")


class FailedRestaurantTableTests(WorkerDatabaseMixin, TestCase):
    def test_restaurant_job_is_persisted_after_first_failed_attempt(self):
        run = ScrapeRun.objects.create(city_requested="Testville")
        restaurant = Restaurant.objects.create(
            city="Testville", restaurant_url="https://example.invalid/failed-table/info"
        )
        job = Job.objects.create(
            run=run,
            kind=Job.RESTAURANT,
            restaurant=restaurant,
            status=Job.QUEUED,
        )

        self.assertFalse(FailedRestaurant.objects.filter(pk=job.pk).exists())

        Job.objects.filter(pk=job.pk).update(status=Job.FAILED, attempts=1, error="boom")

        failed = FailedRestaurant.objects.get(pk=job.pk)
        self.assertEqual(failed.job_ptr_id, job.pk)
        self.assertEqual(failed.attempts, 1)
        self.assertEqual(failed.error, "boom")

    def test_discover_job_is_not_persisted_as_failed_restaurant(self):
        run = ScrapeRun.objects.create(city_requested="Testville")
        job = Job.objects.create(run=run, kind=Job.DISCOVER, status=Job.QUEUED)

        Job.objects.filter(pk=job.pk).update(attempts=1, error="boom")

        self.assertFalse(FailedRestaurant.objects.filter(pk=job.pk).exists())
