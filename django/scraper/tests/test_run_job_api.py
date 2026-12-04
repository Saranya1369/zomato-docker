from datetime import datetime, timezone

from django.test import SimpleTestCase, TestCase
from rest_framework.test import APIClient

from scraper.models import Job, Location, Restaurant, Review, ScrapeRun
from scraper.serializers import RunSerializer


class RunProgressTests(SimpleTestCase):
    def test_api_progress_keeps_discovery_denominator_and_half_up_rounding(self):
        cases = [
            # target, discovered, done, failed, expected percent
            (0, 0, 0, 0, 0),
            (2, 8, 1, 0, 13),
            (8, 2, 1, 0, 13),
            (0, 0, 2, 1, 100),
            (10, 10, 2, 3, 50),
        ]
        for target, discovered, done, failed, expected in cases:
            with self.subTest(target=target, discovered=discovered, done=done, failed=failed):
                run = ScrapeRun(
                    processing_target=target, discovered=discovered,
                    jobs_done=done, jobs_failed=failed,
                )
                self.assertEqual(RunSerializer(run).data['percent'], expected)


class RunJobApiTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.location = Location.objects.create(name='Chennai')
        cls.scrape_run = ScrapeRun.objects.create(
            city_requested='Chennai requested', city='Chennai', location=cls.location,
            status=ScrapeRun.PROCESSING, discovered=8, processing_target=2,
            api_reported_total=12, discovery_page=3, details_passed=1,
            jobs_done=1, reviews_saved=2, reviews_completed=1,
        )
        cls.restaurant = Restaurant.objects.create(
            location=cls.location, request_id=cls.scrape_run.run_uuid,
            city='Chennai', restaurant_name='Cafe', restaurant_id='z123',
            restaurant_url='https://example.invalid/cafe', rating='4.5', cuisine='Indian',
            mobile_number='1234567890', address='Main Street', postal_code='600001',
            opening_hours='9 AM–9 PM', review_status='complete', total_reviews=2,
        )
        Review.objects.bulk_create([
            Review(restaurant=cls.restaurant, review_id=f'r{i}', page=1, position=i)
            for i in range(2)
        ])
        cls.discovery_job = Job.objects.create(run=cls.scrape_run, kind=Job.DISCOVER)
        cls.restaurant_job = Job.objects.create(
            run=cls.scrape_run, kind=Job.RESTAURANT, restaurant=cls.restaurant,
            status=Job.RUNNING, stage='Reading reviews', worker='worker-1',
            attempts=1, error='Previous failure',
        )
        cls.failed_job = Job.objects.create(
            run=cls.scrape_run, kind=Job.DISCOVER, status=Job.FAILED,
        )
        cls.done_job = Job.objects.create(
            run=cls.scrape_run, kind=Job.DISCOVER, status=Job.DONE,
        )
        cls.timestamp = datetime(2026, 1, 2, 3, 4, 5, 123456, tzinfo=timezone.utc)
        ScrapeRun.objects.update(created_at=cls.timestamp)
        Job.objects.update(created_at=cls.timestamp)
        Job.objects.filter(pk=cls.restaurant_job.pk).update(started_at=cls.timestamp)
        Job.objects.filter(pk__in=[cls.failed_job.pk, cls.done_job.pk]).update(
            started_at=cls.timestamp, finished_at=cls.timestamp,
        )

    def setUp(self):
        self.client = APIClient()

    def expected_run(self, urls_stored=None):
        return {
            'id': self.scrape_run.pk, 'run_uuid': str(self.scrape_run.run_uuid),
            'city_requested': 'Chennai requested', 'city': 'Chennai',
            'status': 'processing', 'cancel_requested': False, 'error': '',
            'discovered': 8, 'api_reported_total': 12, 'discovery_page': 3,
            'processing_target': 2, 'details_passed': 1, 'details_failed': 0,
            'jobs_done': 1, 'jobs_failed': 0, 'reviews_saved': 2,
            'reviews_completed': 1, 'reviews_no_reviews': 0, 'reviews_partial': 0,
            'reviews_failed': 0, 'reviews_cancelled': 0,
            'created_at': '2026-01-02T03:04:05.123456Z', 'finished_at': None,
            'location_id': str(self.location.pk), 'location_name': 'Chennai',
            'urls_stored': urls_stored, 'percent': 13,
        }

    def expected_discovery_job(self):
        return {
            'id': self.discovery_job.pk, 'kind': 'discover', 'status': 'queued',
            'stage': '', 'worker': '', 'attempts': 0, 'error': '',
            'created_at': '2026-01-02T03:04:05.123456Z',
            'started_at': None, 'finished_at': None,
            'run_id': self.scrape_run.pk, 'run_city': 'Chennai requested',
            'restaurant_id': None, 'zomato_restaurant_id': '', 'restaurant_name': '',
            'restaurant_url': '', 'request_id': None, 'restaurant_uuid': None,
            'restaurant_city': '', 'rating': '', 'cuisine': '', 'mobile_number': '',
            'address': '', 'postal_code': '', 'opening_hours': '', 'review_status': '',
            'total_reviews': 0, 'saved_reviews': 0,
        }

    def expected_restaurant_job(self):
        return {
            **self.expected_discovery_job(),
            'id': self.restaurant_job.pk, 'kind': 'restaurant', 'status': 'running',
            'stage': 'Reading reviews', 'worker': 'worker-1', 'attempts': 1,
            'error': 'Previous failure', 'started_at': '2026-01-02T03:04:05.123456Z',
            'restaurant_id': self.restaurant.pk, 'zomato_restaurant_id': 'z123',
            'restaurant_name': 'Cafe', 'restaurant_url': 'https://example.invalid/cafe',
            'request_id': str(self.scrape_run.run_uuid),
            'restaurant_uuid': str(self.restaurant.restaurant_uuid),
            'restaurant_city': 'Chennai', 'rating': '4.5', 'cuisine': 'Indian',
            'mobile_number': '1234567890', 'address': 'Main Street',
            'postal_code': '600001', 'opening_hours': '9 AM–9 PM',
            'review_status': 'complete', 'total_reviews': 2, 'saved_reviews': 2,
        }

    def test_run_list_response_and_query_count(self):
        with self.assertNumQueries(1):
            response = self.client.get('/api/runs/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), [self.expected_run()])

    def test_detail_keeps_job_shapes_counts_order_and_query_count(self):
        with self.assertNumQueries(7):
            response = self.client.get(f'/api/runs/{self.scrape_run.pk}/')
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(set(payload), {'run', 'jobs', 'job_counts', 'running', 'failed', 'pagination'})
        self.assertEqual(payload['run'], self.expected_run(urls_stored=1))
        self.assertEqual(payload['job_counts'], {'queued': 1, 'running': 1, 'failed': 1, 'done': 1})
        self.assertEqual(payload['jobs'], [self.expected_restaurant_job()])
        self.assertEqual(payload['running'], [self.expected_restaurant_job()])
        self.assertEqual(payload['failed'][0]['id'], self.failed_job.pk)
        self.assertEqual(payload['failed'][0]['finished_at'], '2026-01-02T03:04:05.123456Z')
        self.assertEqual(payload['pagination'], {
            'page': 1, 'page_size': 50, 'total': 1, 'total_pages': 1,
            'has_previous': False, 'has_next': False, 'start': 1, 'end': 1,
        })

    def test_restaurants_paginate_without_losing_run_wide_status(self):
        restaurants = Restaurant.objects.bulk_create([
            Restaurant(restaurant_url=f'https://example.invalid/page-{i}')
            for i in range(100)
        ])
        jobs = Job.objects.bulk_create([
            Job(run=self.scrape_run, kind=Job.RESTAURANT, restaurant=restaurant)
            for restaurant in restaurants
        ])
        expected_ids = [self.restaurant_job.pk] + [job.pk for job in jobs]
        url = f'/api/runs/{self.scrape_run.pk}/'
        seen = []
        for page in range(1, 4):
            payload = self.client.get(url, {'page': page}).json()
            self.assertEqual(len(payload['jobs']), 50 if page < 3 else 1)
            self.assertEqual(payload['pagination'], {
                'page': page, 'page_size': 50, 'total': 101, 'total_pages': 3,
                'has_previous': page > 1, 'has_next': page < 3,
                'start': (page - 1) * 50 + 1, 'end': min(page * 50, 101),
            })
            seen.extend(job['id'] for job in payload['jobs'])
            self.assertEqual(payload['running'], [self.expected_restaurant_job()])
            self.assertEqual(payload['failed'][0]['id'], self.failed_job.pk)
            self.assertEqual(payload['job_counts'], {'queued': 101, 'running': 1, 'failed': 1, 'done': 1})
        self.assertEqual(seen, expected_ids)
        self.assertEqual(self.client.get(url, {'page': 'invalid'}).json()['pagination']['page'], 1)
        self.assertEqual(self.client.get(url, {'page': 999}).json()['pagination']['page'], 3)

        response = self.client.get(f'/runs/{self.scrape_run.pk}/', {'page': 2})
        self.assertEqual(response.status_code, 200)
        self.assertEqual([job.pk for job in response.context['jobs']], expected_ids[50:100])
        self.assertContains(response, 'Restaurants in this run (101)')
        self.assertContains(response, '?page=1')
        self.assertContains(response, '?page=3')

    def test_empty_run_has_empty_restaurant_page(self):
        run = ScrapeRun.objects.create(city_requested='Empty')
        payload = self.client.get(f'/api/runs/{run.pk}/').json()
        self.assertEqual(payload['jobs'], [])
        self.assertEqual(payload['pagination'], {
            'page': 1, 'page_size': 50, 'total': 0, 'total_pages': 1,
            'has_previous': False, 'has_next': False, 'start': 0, 'end': 0,
        })

    def test_queue_uses_same_serializers_without_extra_queries(self):
        with self.assertNumQueries(8):
            response = self.client.get('/api/queue/')
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(set(payload), {
            'counts', 'by_kind', 'running', 'queued', 'failed', 'recent_done',
            'active_workers', 'active_runs',
        })
        self.assertEqual(payload['counts'], {'queued': 1, 'running': 1, 'failed': 1, 'done': 1})
        self.assertEqual(payload['by_kind'], {'discover': 3, 'restaurant': 1})
        self.assertEqual(payload['running'], [self.expected_restaurant_job()])
        self.assertEqual(payload['queued'], [self.expected_discovery_job()])
        for key, job, status in [('failed', self.failed_job, 'failed'), ('recent_done', self.done_job, 'done')]:
            self.assertEqual(payload[key], [{
                **self.expected_discovery_job(), 'id': job.pk, 'status': status,
                'started_at': '2026-01-02T03:04:05.123456Z',
                'finished_at': '2026-01-02T03:04:05.123456Z',
            }])
        self.assertEqual(payload['active_workers'], ['worker-1'])
        self.assertEqual(payload['active_runs'], [self.expected_run()])

    def test_run_without_location_keeps_city_count_and_nullable_fields(self):
        ScrapeRun.objects.filter(pk=self.scrape_run.pk).update(
            location=None, status=ScrapeRun.COMPLETED, finished_at=self.timestamp,
        )
        expected = {
            **self.expected_run(urls_stored=1), 'location_id': None, 'location_name': None,
            'status': 'completed', 'finished_at': '2026-01-02T03:04:05.123456Z',
        }
        self.assertEqual(
            self.client.get(f'/api/runs/{self.scrape_run.pk}/').json()['run'], expected,
        )
        ScrapeRun.objects.filter(pk=self.scrape_run.pk).update(city='')
        payload = self.client.get(f'/api/runs/{self.scrape_run.pk}/').json()
        self.assertEqual(payload['run']['urls_stored'], 0)
        self.assertEqual(self.client.get('/api/queue/').json()['active_runs'], [])

    def test_restaurant_job_with_no_request_or_reviews_and_missing_run(self):
        Restaurant.objects.filter(pk=self.restaurant.pk).update(request_id=None)
        Review.objects.all().delete()
        payload = self.client.get(f'/api/runs/{self.scrape_run.pk}/').json()
        self.assertEqual(payload['jobs'][0], {
            **self.expected_restaurant_job(), 'request_id': None, 'saved_reviews': 0,
        })
        response = self.client.get('/api/runs/999999/')
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json(), {'error': 'Run not found'})
