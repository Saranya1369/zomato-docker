import unittest
from unittest.mock import patch

import requests

from worker import zomato_client as client
from worker import zomato_location as location
from worker import zomato_discovery as discovery


def suggestion(name, entity_id, entity_type="city"):
    return {"entity_name": name, "entity_id": entity_id, "entity_type": entity_type}


class CityResolutionTests(unittest.TestCase):
    def test_geocoded_city_without_entity_id(self):
        geographic = {
            "entity_id": 0,
            "entity_name": "Tirupati, Andhra Pradesh, India",
            "location_type": "geocode",
            "place": {
                "place_id": "tirupati-place",
                "place_type": "GOOGLE_PLACE",
                "place_name_main": "Tirupati",
                "latitude": 13.628,
                "longitude": 79.419,
            },
        }
        for returned_city in ["Tirupati", "Delhi NCR"]:
            with self.subTest(returned_city=returned_city):
                with patch.object(location, "request_json", side_effect=[
                    {"locationSuggestions": [
                        suggestion("Tirupati, Raipur Khadar, Sector 126, Noida", 222698, "point_of_interest"),
                        geographic,
                    ]},
                    {"locationDetails": {
                        "entityId": 171821, "entityType": "subzone",
                        "cityId": 11323, "cityName": returned_city,
                        "placeId": "tirupati-place",
                    }},
                ]) as request, patch.object(location, "log"):
                    if returned_city == "Tirupati":
                        city = client.resolve_city(requests.Session(), "Tirupati")
                        self.assertEqual(city["city_id"], 11323)
                        params = request.call_args.kwargs["params"]
                        self.assertEqual(params["placeId"], "tirupati-place")
                        self.assertEqual(params["entity_id"], 0)
                        self.assertEqual(params["lat"], 13.628)
                    else:
                        with self.assertRaisesRegex(RuntimeError, "location mismatch"):
                            client.resolve_city(requests.Session(), "Tirupati")

    def test_restaurant_page_cannot_switch_city(self):
        session = requests.Session()
        with patch.object(session, "get") as get, patch.object(
            discovery, "extract_search_context_from_html",
            return_value=("search-id", 10, {}, {}, {"cityId": 1, "cityName": "Delhi NCR"}, []),
        ), patch.object(discovery, "log"):
            get.return_value.status_code = 200
            with self.assertRaisesRegex(RuntimeError, "Restaurant page location mismatch"):
                client.initial_search_context(session, {"city_name": "Tirupati", "city_id": 11323})

    def resolve(self, suggestions, details, query="Tirupati"):
        with patch.object(location, "request_json", side_effect=[
            {"location_suggestions": suggestions},
            {"locationDetails": details},
        ]) as request, patch.object(location, "log"):
            result = client.resolve_city(requests.Session(), query)
            self.assertEqual(request.call_args.kwargs["params"]["entity_id"], 100)
            return result

    def test_exact_city_wins_over_unrelated_first_result(self):
        result = self.resolve(
            [suggestion("Delhi NCR", 1), suggestion("Tirupati", 100)],
            {"entityId": "100", "entityType": "city", "cityName": "Tirupati"},
        )
        self.assertEqual(result["city_name"], "Tirupati")

    def test_unrelated_suggestions_never_trigger_location_selection(self):
        with patch.object(location, "request_json", return_value={
            "location_suggestions": [suggestion("Delhi NCR", 1)],
        }) as request, patch.object(location, "log"):
            with self.assertRaisesRegex(RuntimeError, "No matching.*Tirupati"):
                client.resolve_city(requests.Session(), "Tirupati")
            self.assertEqual(request.call_count, 1)

    def test_location_response_cannot_switch_city_or_entity(self):
        for details in [
            {"entityId": 1, "entityType": "city", "cityName": "Delhi NCR"},
            {"entityId": 100, "entityType": "city", "cityName": "Delhi NCR"},
            {"entityId": 100, "entityType": "subzone", "cityName": "Tirupati"},
        ]:
            with self.subTest(details=details):
                with self.assertRaisesRegex(RuntimeError, "location mismatch"):
                    self.resolve([suggestion("Tirupati", 100)], details)

    def test_name_normalization(self):
        result = self.resolve(
            [suggestion("TIRUPATI, India", 100)],
            {"entityId": 100, "entityType": "city", "cityName": "Tirupati"},
            " tirupati ",
        )
        self.assertEqual(result["city_name"], "Tirupati")

    def test_ambiguous_matches_are_rejected(self):
        with self.assertRaisesRegex(RuntimeError, "Multiple Zomato locations"):
            self.resolve([suggestion("Tirupati", 100), suggestion("Tirupati", 101)], {})

    def test_locality_preset_still_resolves_parent_city(self):
        result = self.resolve(
            [suggestion("Visakhapatnam", 100)],
            {"entityId": 100, "entityType": "city", "cityName": "Visakhapatnam"},
            "Siripuram",
        )
        self.assertEqual(result["page_path"], "/visakhapatnam/siripuram-restaurants")


if __name__ == "__main__":
    unittest.main()
