from django.test import TestCase
from django.urls import reverse

from ..models import ScrapeRun


class RunHistoryTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        ScrapeRun.objects.bulk_create([
            ScrapeRun(city_requested=f"City {number}", status=ScrapeRun.COMPLETED)
            for number in range(55)
        ])

    def test_api_returns_entire_history_newest_first(self):
        response = self.client.get(reverse("api_runs"))
        self.assertEqual(response.status_code, 200)
        expected = list(ScrapeRun.objects.order_by("-created_at", "-pk").values_list("pk", flat=True))
        self.assertEqual([run["id"] for run in response.json()], expected)

    def test_api_still_honors_explicit_limit(self):
        response = self.client.get(reverse("api_runs"), {"limit": 20})
        self.assertEqual(len(response.json()), 20)

    def test_home_displays_older_runs_and_total(self):
        response = self.client.get(reverse("home"))
        self.assertEqual(len(response.context["runs"]), 55)
        self.assertContains(response, "All runs (55)")
        self.assertContains(response, "City 0")
