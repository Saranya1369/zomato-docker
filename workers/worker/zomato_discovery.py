"""Restaurant discovery, search payloads and pagination."""

import os
import json
import re
import time
from urllib.parse import quote_plus, urljoin

from .zomato_session import BASE_URL, log
from .zomato_http import request_json
from . import zomato_http as http

from .zomato_utils import (
    city_url_slug,
    first_value,
    parse_json,
    clean,
    normalize_rating,
    recursive_find,
    page_sections,
)


SEARCH_URL = BASE_URL + "/webroutes/search/home"


PAGINATION_DELAY = float(os.getenv("PAGINATION_DELAY", "0.5"))


def initial_search_context(session, city):
    """
    Read Zomato's genuine search ID from the city page, then use the search API.
    """
    page_path = city.get("page_path") or f"/{city_url_slug(city['city_name'])}/restaurants"
    page_url = urljoin(BASE_URL, page_path)
    if "?" not in page_url:
        page_url += "?context=dineout"
    log(f"\n[2/5] Loading the selected location page with Requests: {page_url}")
    response = session.get(
        page_url,
        headers={
            "referer": BASE_URL + "/",
            "sec-fetch-dest": "document",
            "sec-fetch-mode": "navigate",
        },
        timeout=http.REQUEST_TIMEOUT,
    )
    if response.status_code in (401, 403):
        raise PermissionError(
            f"HTTP {response.status_code} while opening the city page. "
            "Refresh your browser cookies and matching CSRF token."
        )
    response.raise_for_status()
    session.headers["referer"] = page_url

    search_id, total, postback, search_metadata, location, cards = (
        extract_search_context_from_html(response.text, include_cards=True)
    )
    if not search_id:
        with open("city_restaurants_page.html", "w", encoding="utf-8") as handle:
            handle.write(response.text)
        raise RuntimeError(
            "The city page did not expose a genuine search ID. "
            "Saved city_restaurants_page.html. Refresh the session or check "
            "whether Zomato changed its page metadata; no ID was invented."
        )
    if not location:
        raise RuntimeError(
            "The city page did not expose its resolved location context. "
            "Saved city_restaurants_page.html; refusing to send a mismatched "
            "location in the search API request."
        )

    if (
        str(location.get("cityId")) != str(city.get("city_id"))
        or city_url_slug(str(location.get("cityName", "")))
        != city_url_slug(city["city_name"])
    ):
        raise RuntimeError(
            f"Restaurant page location mismatch: expected {city['city_name']!r}, "
            f"received {location.get('cityName')!r}. Refusing to switch cities."
        )

    location_fields = {
        "city_name": "cityName",
        "city_id": "cityId",
        "country_id": "countryId",
        "country_name": "countryName",
        "entity_id": "entityId",
        "entity_type": "entityType",
        "latitude": "latitude",
        "longitude": "longitude",
        "user_defined_latitude": "userDefinedLatitude",
        "user_defined_longitude": "userDefinedLongitude",
        "place_id": "placeId",
        "cell_id": "cellId",
        "delivery_subzone_id": "deliverySubzoneId",
        "place_type": "placeType",
        "place_name": "placeName",
        "display_title": "displayTitle",
        "o2_serviceable": "o2Serviceable",
        "is_o2_city": "isO2City",
        "fetch_from_google": "fetchFromGoogle",
        "fetched_from_cookie": "fetchedFromCookie",
        "address_id": "addressId",
        "location_type": "locationType",
        "is_order_location": "isOrderLocation",
        "entity_name": "entityName",
        "order_location_name": "orderLocationName",
        "is_o2_only_city": "isO2OnlyCity",
    }
    for city_key, location_key in location_fields.items():
        if location_key in location:
            city[city_key] = location[location_key]

    city_id = city.get("city_id")
    ltv = first_value(location, "ltv", default=city_id)
    lty = first_value(location, "lty", default=city.get("entity_type", "city"))
    locus = {
        "addressId": location.get("addressId", 0),
        "lat": location.get("latitude", 0),
        "lng": location.get("longitude", 0),
        "cityId": city_id,
        "ltv": ltv,
        "lty": lty,
        "fetchFromGoogle": location.get("fetchFromGoogle", False),
        "dszId": location.get("deliverySubzoneId", 0),
        "fen": location.get("entityName") or location.get("displayTitle", ""),
    }
    session.cookies.set("fbcity", str(city_id), domain="www.zomato.com")
    session.cookies.set("ltv", str(ltv), domain="www.zomato.com")
    session.cookies.set("lty", str(lty), domain="www.zomato.com")
    session.cookies.set(
        "locus",
        quote_plus(json.dumps(locus, separators=(",", ":"))),
        domain="www.zomato.com",
    )

    offset = int(postback.get("solr_offset", 0))
    page = int(postback.get("page", 1))
    shown = int(postback.get("total_restaurants_shown", offset))
    log(f"[2/5] Genuine search ID found: {search_id}")
    return {
        "page": page,
        "offset": offset,
        "shown": shown,
        "total": total,
        "search_id": search_id,
        "search_metadata": search_metadata,
        "location": location,
        "initial_cards": cards,
    }


def extract_search_context_from_html(body, include_cards=False):
    """Read pagination and, optionally, the results already served in HTML."""
    def result(search_id=None, total=0, postback=None, metadata=None, location=None, cards=None):
        context = (search_id, total, postback or {}, metadata or {}, location or {})
        return (*context, cards or []) if include_cards else context

    match = re.search(
        r'window\.__PRELOADED_STATE__\s*=\s*JSON\.parse\(("(?:\\.|[^"\\])*")\)',
        body,
    )
    if not match:
        return result()

    try:
        state = json.loads(json.loads(match.group(1)))
        pages = state.get("pages", {})
        current_page = pages.get("current", {})
        page_url = current_page.get("pageUrl")
        page = pages.get("search", {}).get(page_url, {})
        sections = page.get("sections", {})
        cards = sections.get("SECTION_SEARCH_RESULT", [])
        if not isinstance(cards, list):
            cards = []
        section = sections.get("SECTION_SEARCH_META_INFO", {})
        metadata = section.get("searchMetaData", {})
        location = state.get("location", {}).get("currentLocation", {})
        if not isinstance(metadata, dict):
            return result()
        if not isinstance(location, dict):
            location = {}

        previous = parse_json(metadata.get("previousSearchParams"))
        postback = parse_json(metadata.get("postbackParams"))
        search_id = (
            postback.get("search_id")
            or previous.get("PreviousSearchId")
        )
        total = int(metadata.get("totalResults") or 0)
        return result(search_id, total, postback, metadata, location, cards)
    except (AttributeError, TypeError, ValueError, json.JSONDecodeError):
        return result()


def make_filters(search_id, page, offset, shown, total, search_metadata=None):
    if search_metadata:
        metadata = dict(search_metadata)
    else:
        previous = {
            "PreviousSearchId": search_id,
            "PreviousSearchFilter": [
                '{"category_context":"go_out_home"}',
                "",
                '{"context":"dineout_home"}',
            ],
        }
        postback = {
            "search_id": search_id,
            "solr_offset": offset,
            "page": page,
            "total_restaurants_shown": shown,
            "total_results_shown": shown,
            "vg_set": True,
        }
        metadata = {
            "previousSearchParams": json.dumps(previous, separators=(",", ":")),
            "postbackParams": json.dumps(postback, separators=(",", ":")),
            "totalResults": total,
            "hasMore": True,
            "getInactive": False,
        }

    filters = {
        "searchMetadata": metadata,
        "dineoutAdsMetaData": {},
        "appliedFilter": [
            {
                "filterType": "category_sheet",
                "filterValue": "go_out_home",
                "isHidden": True,
                "isApplied": True,
                "postKey": '{"category_context":"go_out_home"}',
            },
            {
                "filterType": "context",
                "filterValue": "dineout_home",
                "isHidden": True,
                "isApplied": True,
                "postKey": '{"context":"dineout_home"}',
            },
        ],
        "urlParamsForAds": {},
    }
    return json.dumps(filters, separators=(",", ":"))


def make_search_payload(city, search_id, page, offset, shown, total, search_metadata=None):
    payload = {
        "context": "dineout",
        "filters": make_filters(
            search_id, page, offset, shown, total, search_metadata
        ),
        "addressId": city.get("address_id", 0),
        "entityId": str(city["entity_id"]),
        "entityType": str(city["entity_type"]),
        "locationType": str(city.get("location_type", "")),
        "isOrderLocation": city.get("is_order_location", 1),
        "cityId": str(city["city_id"]),
        "latitude": float(city["latitude"]),
        "longitude": float(city["longitude"]),
        "userDefinedLatitude": float(city["user_defined_latitude"]),
        "userDefinedLongitude": float(city["user_defined_longitude"]),
        "entityName": str(city.get("entity_name", city["display_title"])),
        "orderLocationName": str(city.get("order_location_name", city["display_title"])),
        "cityName": str(city["city_name"]),
        "countryId": str(city.get("country_id", 1)),
        "countryName": str(city["country_name"]),
        "displayTitle": str(city["display_title"]),
        "o2Serviceable": city["o2_serviceable"],
        "placeId": str(city["place_id"]),
        "deliverySubzoneId": city["delivery_subzone_id"],
        "placeType": str(city["place_type"]),
        "cellId": str(city["cell_id"]),
        "placeName": str(city["place_name"]),
        "isO2City": city["is_o2_city"],
        "fetchFromGoogle": city["fetch_from_google"],
        "fetchedFromCookie": city["fetched_from_cookie"],
        "isO2OnlyCity": city.get("is_o2_only_city", False),
        "address_template": [],
        "otherRestaurantsUrl": "",
    }
    return payload


def normalize_search_metadata(meta):
    """Return the nested server metadata in a predictable Python structure."""
    meta = meta if isinstance(meta, dict) else {}
    previous_raw = meta.get("previousSearchParams", "{}")
    postback_raw = meta.get("postbackParams", "{}")
    previous = parse_json(previous_raw)
    postback = parse_json(postback_raw)

    normalized = dict(meta)
    normalized["_previous"] = previous
    normalized["_postback"] = postback
    return normalized


def next_search_metadata(meta, fallback_page, fallback_offset, fallback_shown):
    """
    Use Zomato's returned pagination cursor unchanged.

    The server's postbackParams already contains the next offset.
    Do not add another 12 to it.
    """

    normalized = normalize_search_metadata(meta)

    previous = normalized.get("_previous") or {}
    postback = normalized.get("_postback") or {}

    search_id = (
        postback.get("search_id")
        or previous.get("PreviousSearchId")
    )

    if not search_id:
        return None, None, None, None

    try:
        response_page = int(postback.get("page", fallback_page))
        response_offset = int(
            postback.get("solr_offset", fallback_offset)
        )
    except (TypeError, ValueError):
        return None, None, None, None

    # Advance the request page, but preserve the server's offset.
    next_page = response_page + 1
    next_offset = response_offset

    # Keep the original server-issued metadata unchanged.
    next_meta = dict(meta)

    return search_id, next_page, next_offset, next_meta


def search_meta(data):
    sections = page_sections(data)
    section = sections.get("SECTION_SEARCH_META_INFO", {})
    if isinstance(section, dict):
        meta = section.get("searchMetaData", section)
        return meta if isinstance(meta, dict) else {}
    return {}


def search_cards(data):
    cards = page_sections(data).get("SECTION_SEARCH_RESULT", [])
    return cards if isinstance(cards, list) else []


def card_to_restaurant(card, city_name):
    if not isinstance(card, dict) or card.get("type") not in (None, "restaurant"):
        return None
    info = card.get("info") if isinstance(card, dict) else {}
    info = info if isinstance(info, dict) else {}
    action = card.get("cardAction") or {}
    click_url = action.get("clickUrl") if isinstance(action, dict) else None
    if not click_url:
        click_url = info.get("url") or info.get("urlSlug")
    restaurant_url = urljoin(BASE_URL, click_url) if click_url else ""

    restaurant_id = first_value(info, "resId", "res_id", "restaurantId", "restaurant_id")
    if not restaurant_id:
        restaurant_id = recursive_find(info, ["resId", "res_id", "restaurantId", "restaurant_id"])
    restaurant_name = first_value(info, "name", "resName", "title")
    if not restaurant_id and not restaurant_url:
        return None

    cuisines = info.get("cuisine") or info.get("cuisines") or []
    if isinstance(cuisines, list):
        cuisines = clean([
            item.get("name", item) if isinstance(item, dict) else item
            for item in cuisines
        ])
    else:
        cuisines = clean(cuisines)

    rating = info.get("rating")
    rating_new = info.get("ratingNew")
    if isinstance(rating_new, dict):
        dining = (rating_new.get("ratings") or {}).get("DINING") or {}
        rating = dining.get("rating") or rating
    if not rating:
        rating = recursive_find(
            card,
            ["aggregateRating", "ratingText", "ratingValue", "rating", "ratings"],
        )
    rating = normalize_rating(rating)

    review_count = first_value(
        info, "ratingCount", "reviewCount", "reviewsCount", "ratingsCount",
        default=""
    )
    if not review_count:
        rating_info = info.get("rating")
        if isinstance(rating_info, dict):
            review_count = first_value(rating_info, "votes", "reviewCount", default="")
    if not review_count:
        review_count = recursive_find(
            card,
            ["ratingCount", "reviewCount", "reviewsCount", "ratingsCount", "votes"],
        )
    if isinstance(review_count, dict):
        review_count = first_value(review_count, "text", "count", "value", default="")

    return {
        "restaurant_id": str(restaurant_id) if restaurant_id is not None else "",
        "restaurant_name": clean(restaurant_name),
        "restaurant_url": restaurant_url,
        "city": city_name,
        "cuisine": cuisines,
        "rating": clean(rating),
        "reviews_count": clean(review_count),
    }


def discover_restaurants(
    session, city, search_id,
    start_page, start_offset, start_shown, start_total,
    search_metadata=None, url_collection=None, stop_check=None, progress_callback=None,
    on_new_restaurant=None, initial_cards=None,
):
    log("\n[3/5] Discovering restaurants with sequential pagination...")
    discovered = {}
    previous_signatures = set()
    pages_done = 0

    page = int(start_page)
    offset = int(start_offset)
    shown = int(start_shown)
    total = int(start_total or 0)
    has_more = True

    def collect_cards(cards):
        ids = []
        added = 0
        for card in cards:
            if stop_check and stop_check():
                break
            item = card_to_restaurant(card, city["city_name"])
            if not item:
                continue
            key = item["restaurant_id"] or item["restaurant_url"]
            ids.append(key)
            if key not in discovered:
                discovered[key] = item
                added += 1
                if on_new_restaurant:
                    on_new_restaurant(item)
            if url_collection is not None and item.get("restaurant_url"):
                url_collection.update_one(
                    {"restaurant_url": item["restaurant_url"]},
                    {"$set": {
                        "restaurant_url": item["restaurant_url"],
                        "restaurant_id": item.get("restaurant_id", ""),
                        "restaurant_name": item.get("restaurant_name", ""),
                        "city": city["city_name"],
                    }},
                    upsert=True,
                )
        return ids, added

    # The HTML cursor is already past these results (e.g. offset 9).
    # Save them through the same callback/deduplication path before any POST.
    if initial_cards is not None:
        _, added = collect_cards(initial_cards)
        log(f"Initial city page: {added} unique restaurants; next offset={offset}; total={total}")
        if progress_callback:
            progress_callback(len(discovered), total, page)
        has_more = bool((search_metadata or {}).get("hasMore", True))

    while has_more:
        if stop_check and stop_check():
            log("Discovery cancelled by the dashboard.")
            break
        payload = make_search_payload(
            city, search_id, page, offset, shown, total,
            search_metadata=search_metadata,
        )
        data = request_json(session, "POST", SEARCH_URL, json=payload)
        cards = search_cards(data)
        meta = search_meta(data)
        normalized = normalize_search_metadata(meta)

        postback = normalized.get("_postback") or {}

        log(
            f"PAGINATION DEBUG | "
            f"Request page={page} | "
            f"Request offset={offset} | "
            f"Server page={postback.get('page')} | "
            f"Server offset={postback.get('solr_offset')} | "
            f"Server shown={postback.get('total_restaurants_shown')} | "
            f"hasMore={meta.get('hasMore')} | "
            f"total={meta.get('totalResults')}"
        )

        if not cards:
            if discovered and meta.get("hasMore") is False:
                log(f"Page {page}: end of results; {len(discovered)} unique restaurants retained.")
                break
            with open("search_response_unrecognized.json", "w", encoding="utf-8") as handle:
                json.dump(data, handle, ensure_ascii=False, indent=2)
            if pages_done == 0:
                with open("search_first_request.json", "w", encoding="utf-8") as handle:
                    json.dump(payload, handle, ensure_ascii=False, indent=2)
                raise RuntimeError(
                    "The first Dineout API response contained zero restaurant "
                    f"cards (totalResults={meta.get('totalResults', 0)}, "
                    f"hasMore={meta.get('hasMore', False)}). "
                    "Saved search_response_unrecognized.json. If the city "
                    "page shows restaurants, refresh the session cookies and "
                    "retry. The request used the genuine search ID from the "
                    "city page; no search ID was fabricated."
                )
            log(f"Page {page} returned zero cards; stopping pagination.")
            with open("empty_page_diagnostic.json", "w", encoding="utf-8") as f:
                json.dump({
                    "request_payload": payload,
                    "response": data,
                    "request_page": page,
                    "request_offset": offset,
                    "metadata": meta
                }, f, indent=2, ensure_ascii=False)
            break

        ids, added = collect_cards(cards)

        signature = tuple(ids)
        if signature in previous_signatures:
            log(f"Page {page} repeated a previous result set; stopping safely.")
            break
        previous_signatures.add(signature)
        pages_done += 1

        try:
            server_total = int(meta.get("totalResults") or 0)
        except (TypeError, ValueError):
            server_total = 0
        if server_total:
            total = server_total

        has_more = bool(meta.get("hasMore", False))
        normalized = normalize_search_metadata(meta)
        postback = normalized.get("_postback") or {}
        log(
            f"Page {page}: {len(cards)} cards; {added} new; "
            f"{len(discovered)} unique; hasMore={has_more}; total={total}"
        )
        if pages_done == 1:
            log(f"Using Zomato's genuine search ID: {search_id}")
        if progress_callback:
            progress_callback(len(discovered), total, page)

        if not has_more:
            break

        if not search_id:
            log("No genuine server-issued search ID; stopping rather than inventing one.")
            break

        next_id, next_page, next_offset, next_meta = next_search_metadata(
            meta, page, offset, shown
        )
        if not next_id or not next_meta:
            log("The response did not provide a usable next-page cursor; stopping safely.")
            break

        search_id = next_id
        page = next_page
        offset = next_offset
        shown = next_offset
        search_metadata = next_meta

        log(f"Waiting {PAGINATION_DELAY:.1f}s before requesting the next search page...")
        time.sleep(PAGINATION_DELAY)

    return list(discovered.values()), total
