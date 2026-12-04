"""Initial HTML results must be collected before following its cursor."""
import json
from unittest import TestCase, mock

import requests

from worker import zomato_discovery as discovery


def card(number):
    return {
        "type": "restaurant",
        "info": {"resId": number, "name": f"Restaurant {number}"},
        "cardAction": {"clickUrl": f"/mussoorie/restaurant-{number}/info"},
    }


def metadata(has_more=True, total=356):
    return {
        "postbackParams": json.dumps({
            "search_id": "test-search", "solr_offset": 9, "page": 1,
            "total_restaurants_shown": 9,
        }),
        "totalResults": total, "hasMore": has_more,
    }


class InitialDiscoveryTests(TestCase):
    def setUp(self):
        self.city = {"city_name": "Mussoorie", "city_id": 11304}
        self.cards = [card(i) for i in range(1, 10)]

    def test_initial_context_retains_cards_and_server_cursor(self):
        path = "/mussoorie/restaurants"
        state = {
            "pages": {
                "current": {"pageUrl": path},
                "search": {path: {"sections": {
                    "SECTION_SEARCH_RESULT": [{"type": "COLLECTION_RAIL"}, *self.cards],
                    "SECTION_SEARCH_META_INFO": {"searchMetaData": metadata()},
                }}},
            },
            "location": {"currentLocation": {"cityId": 11304, "cityName": "Mussoorie"}},
        }
        html = "<script>window.__PRELOADED_STATE__ = JSON.parse(" + json.dumps(json.dumps(state)) + ");</script>"
        session = requests.Session()
        with mock.patch.object(session, "get", return_value=mock.Mock(status_code=200, text=html)):
            context = discovery.initial_search_context(session, self.city)
        self.assertEqual((context["offset"], context["shown"], context["page"]), (9, 9, 1))
        self.assertEqual(context["initial_cards"][1:], self.cards)
        self.assertEqual(context["search_metadata"], metadata())
        # Existing callers of the exported metadata parser retain its old tuple.
        self.assertEqual(len(discovery.extract_search_context_from_html(html)), 5)

    def discover(self, initial_cards=None, meta=None, **kwargs):
        return discovery.discover_restaurants(
            mock.Mock(), self.city, "test-search", 1, 9, 9, 356,
            search_metadata=meta if meta is not None else metadata(),
            initial_cards=self.cards if initial_cards is None else initial_cards,
            **kwargs,
        )

    def test_nine_html_plus_347_api_results_are_all_collected_before_pagination(self):
        callback = mock.Mock()
        progress = mock.Mock()

        def api_response(*args, **kwargs):
            self.assertEqual(callback.call_count, 9)
            return {"sections": {
                "SECTION_SEARCH_RESULT": [card(i) for i in range(10, 357)],
                "SECTION_SEARCH_META_INFO": {"searchMetaData": metadata(False)},
            }}

        with mock.patch.object(discovery, "make_search_payload", return_value={}) as payload, \
                mock.patch.object(discovery, "request_json", side_effect=api_response):
            items, total = self.discover(on_new_restaurant=callback, progress_callback=progress)
        self.assertEqual((len(items), total, callback.call_count), (356, 356, 356))
        self.assertEqual(payload.call_args.args[2:5], (1, 9, 9))
        self.assertEqual(payload.call_args.kwargs["search_metadata"], metadata())
        self.assertEqual(progress.call_args_list[0].args, (9, 356, 1))

    def test_overlap_and_collection_rail_do_not_create_duplicate_restaurants(self):
        callback = mock.Mock()
        rail = {"type": "COLLECTION_RAIL", "cardAction": {"clickUrl": "/mussoorie/collections"}}
        response = {"sections": {
            "SECTION_SEARCH_RESULT": [card(9), card(10)],
            "SECTION_SEARCH_META_INFO": {"searchMetaData": metadata(False, 10)},
        }}
        with mock.patch.object(discovery, "make_search_payload", return_value={}), \
                mock.patch.object(discovery, "request_json", return_value=response):
            items, _ = self.discover(initial_cards=[None, rail, *self.cards, card(1)], on_new_restaurant=callback)
        self.assertEqual([item["restaurant_id"] for item in items], [str(i) for i in range(1, 11)])
        self.assertEqual(callback.call_count, 10)

    def test_html_only_city_does_not_request_another_page(self):
        callback = mock.Mock()
        with mock.patch.object(discovery, "request_json") as request:
            items, _ = self.discover(meta=metadata(False, 9), on_new_restaurant=callback)
        request.assert_not_called()
        self.assertEqual((len(items), callback.call_count), (9, 9))

    def test_empty_terminal_api_page_preserves_initial_restaurants(self):
        with mock.patch.object(discovery, "make_search_payload", return_value={}), \
                mock.patch.object(discovery, "request_json", return_value={"sections": {
                    "SECTION_SEARCH_RESULT": [],
                    "SECTION_SEARCH_META_INFO": {"searchMetaData": metadata(False, 9)},
                }}):
            items, _ = self.discover()
        self.assertEqual(len(items), 9)

    def test_cancelled_discovery_neither_saves_initial_cards_nor_requests_pages(self):
        callback = mock.Mock()
        with mock.patch.object(discovery, "request_json") as request:
            items, _ = self.discover(stop_check=lambda: True, on_new_restaurant=callback)
        self.assertEqual(items, [])
        callback.assert_not_called()
        request.assert_not_called()
