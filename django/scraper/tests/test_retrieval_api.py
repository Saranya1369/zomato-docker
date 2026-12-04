from uuid import uuid4

from django.test import TestCase
from rest_framework.test import APIClient

from scraper.models import Location, Restaurant, Review, ScrapeRun


class RetrievalApiTests(TestCase):
    """Protect the dashboard's existing JSON contract during serialization."""

    @classmethod
    def setUpTestData(cls):
        cls.location = Location.objects.create(name="Chennai")
        cls.empty_location = Location.objects.create(name="Empty")
        ScrapeRun.objects.create(city_requested="Chennai", location=cls.location)
        cls.scrape_run = ScrapeRun.objects.create(city_requested="Chennai", location=cls.location)
        cls.restaurant = Restaurant.objects.create(
            location=cls.location,
            request_id=cls.scrape_run.run_uuid,
            city="Chennai",
            restaurant_url="https://example.invalid/cafe",
            restaurant_id="z123",
            restaurant_name="Cafe",
            address="Main Street",
            postal_code="600001",
            mobile_number="1234567890",
            opening_hours="9 AM–9 PM",
            cuisine="Indian",
            rating="4.5",
            reviews_count="2",
            details_saved=True,
            review_status="complete",
            next_review_page=3,
            total_reviews=2,
        )
        cls.pending = Restaurant.objects.create(
            location=cls.location, city="Chennai",
            restaurant_url="https://example.invalid/pending", restaurant_name="Pending",
        )
        cls.unassigned = Restaurant.objects.create(
            city="Other", restaurant_url="https://example.invalid/unassigned",
            restaurant_name="Unassigned",
        )
        cls.later_review = Review.objects.create(
            restaurant=cls.restaurant, review_id="later", review_text="Good food",
            page=2, position=1, request_id=cls.scrape_run.run_uuid,
            restaurant_uuid=cls.restaurant.restaurant_uuid,
        )
        cls.first_review = Review.objects.create(
            restaurant=cls.restaurant, review_id="first", review_text="",
            page=1, position=0,
        )

    def setUp(self):
        self.client = APIClient()

    def test_locations_keep_counts_latest_run_and_null_values(self):
        with self.assertNumQueries(1):
            response = self.client.get('/api/locations/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), [
            {
                "id": str(self.location.pk), "name": "Chennai",
                "created_at": self.location.created_at.isoformat().replace('+00:00', 'Z'),
                "restaurants": 1, "latest_run_uuid": str(self.scrape_run.run_uuid),
            },
            {
                "id": str(self.empty_location.pk), "name": "Empty",
                "created_at": self.empty_location.created_at.isoformat().replace('+00:00', 'Z'),
                "restaurants": 0, "latest_run_uuid": None,
            },
        ])

    def test_restaurant_list_keeps_alias_counts_filters_and_limit(self):
        with self.assertNumQueries(1):
            response = self.client.get('/api/restaurants/', {
                'city': 'chennai', 'q': 'caf', 'status': 'saved',
                'location': str(self.location.pk), 'limit': 1,
            })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), [{
            "id": self.restaurant.pk, "restaurant_name": "Cafe",
            "restaurant_url": "https://example.invalid/cafe",
            "zomato_restaurant_id": "z123", "city": "Chennai", "rating": "4.5",
            "cuisine": "Indian", "reviews_count": "2", "details_saved": True,
            "review_status": "complete",
            "updated_at": self.restaurant.updated_at.isoformat().replace('+00:00', 'Z'),
            "saved_reviews": 2, "location_name": "Chennai",
        }])
        with self.assertNumQueries(1):
            rows = self.client.get('/api/restaurants/').json()
        self.assertIsNone(rows[-1]['location_name'])
        self.assertEqual(rows[-1]['saved_reviews'], 0)

    def test_location_restaurants_keep_dashboard_fields(self):
        with self.assertNumQueries(1):
            response = self.client.get(f'/api/locations/{self.location.pk}/restaurants/')
        self.assertEqual(response.status_code, 200)
        rows = response.json()
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0], {
            "id": self.restaurant.pk, "restaurant_name": "Cafe",
            "restaurant_url": "https://example.invalid/cafe",
            "zomato_restaurant_id": "z123", "city": "Chennai", "rating": "4.5",
            "cuisine": "Indian", "mobile_number": "1234567890", "address": "Main Street",
            "postal_code": "600001", "opening_hours": "9 AM–9 PM",
            "request_id": str(self.scrape_run.run_uuid),
            "restaurant_uuid": str(self.restaurant.restaurant_uuid),
            "reviews_count": "2", "details_saved": True, "review_status": "complete",
            "updated_at": self.restaurant.updated_at.isoformat().replace('+00:00', 'Z'),
            "saved_reviews": 2,
        })
        self.assertIsNone(rows[1]['request_id'])
        self.assertEqual(rows[1]['saved_reviews'], 0)

    def test_detail_keeps_full_fields_review_order_and_nullable_ids(self):
        with self.assertNumQueries(3):
            response = self.client.get(f'/api/restaurants/{self.restaurant.pk}/')
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(set(payload), {'restaurant', 'reviews', 'pagination'})
        # The old detail API returned all model fields except the relation object.
        expected = {
            field.name: getattr(self.restaurant, field.name)
            for field in Restaurant._meta.fields if field.name != 'location'
        }
        expected.update(
            request_id=str(self.scrape_run.run_uuid),
            restaurant_uuid=str(self.restaurant.restaurant_uuid),
            updated_at=self.restaurant.updated_at.isoformat().replace('+00:00', 'Z'),
            location_id=str(self.location.pk), location_name='Chennai',
        )
        self.assertEqual(payload['restaurant'], expected)
        self.assertEqual(payload['reviews'], [
            {
                'id': self.first_review.pk, 'review_id': 'first', 'review_text': '',
                'page': 1, 'position': 0, 'request_id': None, 'restaurant_uuid': None,
            },
            {
                'id': self.later_review.pk, 'review_id': 'later', 'review_text': 'Good food',
                'page': 2, 'position': 1, 'request_id': str(self.scrape_run.run_uuid),
                'restaurant_uuid': str(self.restaurant.restaurant_uuid),
            },
        ])
        empty = self.client.get(f'/api/restaurants/{self.unassigned.pk}/').json()
        self.assertIsNone(empty['restaurant']['location_id'])
        self.assertIsNone(empty['restaurant']['location_name'])
        self.assertIsNone(empty['restaurant']['request_id'])
        self.assertEqual(empty['reviews'], [])
        self.assertEqual(empty['pagination'], {
            'page': 1, 'page_size': 100, 'total': 0, 'total_pages': 1,
            'has_previous': False, 'has_next': False, 'start': 0, 'end': 0,
        })

    def test_reviews_paginate_in_batches_of_100_beyond_old_limit(self):
        Review.objects.bulk_create([
            Review(restaurant=self.unassigned, review_id=f'r{i}', page=1, position=i)
            for i in range(501)
        ])
        url = f'/api/restaurants/{self.unassigned.pk}/'
        seen = []
        for page in range(1, 7):
            payload = self.client.get(url, {'page': page}).json()
            self.assertEqual(len(payload['reviews']), 100 if page < 6 else 1)
            self.assertEqual(payload['pagination'], {
                'page': page, 'page_size': 100, 'total': 501, 'total_pages': 6,
                'has_previous': page > 1, 'has_next': page < 6,
                'start': (page - 1) * 100 + 1, 'end': min(page * 100, 501),
            })
            seen.extend(review['position'] for review in payload['reviews'])
        self.assertEqual(seen, list(range(501)))
        self.assertEqual(self.client.get(url).json()['pagination']['page'], 1)
        self.assertEqual(self.client.get(url, {'page': 'invalid'}).json()['pagination']['page'], 1)
        for page in (0, -1, 999):
            self.assertEqual(self.client.get(url, {'page': page}).json()['pagination']['page'], 6)

        response = self.client.get(f'/restaurants/{self.unassigned.pk}/', {'page': 2})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context['reviews']), 100)
        self.assertEqual(response.context['reviews'][0].position, 100)
        self.assertContains(response, '501 saved')
        self.assertContains(response, '?page=1')
        self.assertContains(response, '?page=3')

    def test_missing_resources_are_preserved(self):
        response = self.client.get('/api/restaurants/999999/')
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json(), {'error': 'Restaurant not found'})
        self.assertEqual(self.client.get('/api/restaurants/?location=invalid').json(), [])
        self.assertEqual(
            self.client.get(f'/api/locations/{uuid4()}/restaurants/').json(), [],
        )
