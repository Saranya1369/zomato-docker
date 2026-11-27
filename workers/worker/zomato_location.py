"""City resolution and location validation."""

import json
import re
from urllib.parse import urlparse

from .zomato_session import BASE_URL, log
from .zomato_http import request_json
from .zomato_utils import (
    first_value,
    city_url_slug,
    normalize_location_key,
)

LOCATION_SEARCH_URL = BASE_URL + "/webroutes/location/search"
LOCATION_GET_URL = BASE_URL + "/webroutes/location/get"


LOCATION_PRESETS = {
    "siripuram": {
        "city_query": "Visakhapatnam",
        "page_path": "/visakhapatnam/siripuram-restaurants",
        "display_title": "Siripuram, Visakhapatnam",
    },
    "siripuram visakhapatnam": {
        "city_query": "Visakhapatnam",
        "page_path": "/visakhapatnam/siripuram-restaurants",
        "display_title": "Siripuram, Visakhapatnam",
    },
    "visakhapatnam siripuram": {
        "city_query": "Visakhapatnam",
        "page_path": "/visakhapatnam/siripuram-restaurants",
        "display_title": "Siripuram, Visakhapatnam",
    },
    "siripuram vizag": {
        "city_query": "Visakhapatnam",
        "page_path": "/visakhapatnam/siripuram-restaurants",
        "display_title": "Siripuram, Visakhapatnam",
    },
}


def recursive_candidates(obj):
    """Yield only objects from recognized location-suggestion arrays."""
    suggestion_keys = {
        "location_suggestions", "locationSuggestions",
        "suggestions", "results", "locations",
    }

    if isinstance(obj, dict):
        for key, value in obj.items():
            if key in suggestion_keys and isinstance(value, list):
                for item in value:
                    if isinstance(item, dict):
                        yield item
            # Search nested response wrappers, but do not yield arbitrary
            # nested dictionaries (icons/labels often contain unrelated `id`).
            if isinstance(value, (dict, list)):
                yield from recursive_candidates(value)
    elif isinstance(obj, list):
        for item in obj:
            if isinstance(item, dict):
                yield from recursive_candidates(item)
            elif isinstance(item, list):
                yield from recursive_candidates(item)


def location_request_plan(requested):
    requested = str(requested or "").strip()
    key = normalize_location_key(requested)
    preset = LOCATION_PRESETS.get(key)
    if preset:
        return dict(preset, requested=requested)

    if requested.lower().startswith(("http://", "https://")):
        path = urlparse(requested).path.strip("/")
        parts = [part for part in path.split("/") if part]
        if parts:
            slug = parts[0].replace("-", " ")
            return {
                "requested": requested,
                "city_query": slug.title(),
                "page_path": "/" + "/".join(parts),
                "display_title": "",
            }

    return {
        "requested": requested,
        "city_query": requested,
        "page_path": "",
        "display_title": "",
    }


def geocoded_city_place(item):
    """Recognize a geographic place, not a similarly named business or POI."""
    place = item.get("place")
    if not isinstance(place, dict):
        return {}
    if (
        item.get("location_type") == "geocode"
        and place.get("place_type") == "GOOGLE_PLACE"
        and place.get("place_id")
        and place.get("place_name_main")
        and place.get("latitude") is not None
        and place.get("longitude") is not None
    ):
        return place
    return {}


def resolve_city(session, city_query):
    requested_location = str(city_query or "").strip()
    plan = location_request_plan(requested_location)
    city_query = plan["city_query"]
    if requested_location and requested_location != city_query:
        log(f"Resolved requested location {requested_location!r} to city {city_query!r}")
    log(f"\n[1/5] Searching for city: {city_query}")
    data = request_json(
        session, "GET", LOCATION_SEARCH_URL,
        params={"q": city_query, "lat": "0", "lon": "0"},
        headers={"referer": BASE_URL + "/"},
    )

    # IMPORTANT: only entity_id/entityId identify a selectable Zomato location.
    # Do not use a generic `id`: nested icons and UI components may have one.
    candidates = list(recursive_candidates(data))
    unique = []
    seen = set()
    skipped_without_entity_id = 0

    for item in candidates:
        entity_id = first_value(item, "entity_id", "entityId")
        if entity_id in (None, "", 0, "0") and not geocoded_city_place(item):
            skipped_without_entity_id += 1
            continue

        name = first_value(
            item, "entity_name", "entityName", "display_title",
            "displayTitle", "title", "name", default=""
        )
        entity_type = first_value(
            item, "entity_type", "entityType", "location_type", "locationType", default=""
        )
        key = (str(entity_id), str(name).strip().casefold(), str(entity_type).strip().casefold())
        if key not in seen:
            seen.add(key)
            unique.append(item)

    if skipped_without_entity_id:
        log(f"Ignored {skipped_without_entity_id} suggestions without a valid entity_id.")

    if not unique:
        with open("location_search_response.json", "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
        raise RuntimeError(
            "Location search returned no selectable results with entity_id/entityId. "
            "Saved location_search_response.json for inspection."
        )

    def suggestion_name(item):
        place = geocoded_city_place(item)
        if place:
            return str(place["place_name_main"]).strip()
        return str(first_value(
            item, "entity_name", "entityName", "display_title", "displayTitle",
            "title", "name", default="Unknown location"
        )).strip()

    def suggestion_type(item):
        return str(first_value(
            item, "entity_type", "entityType", "location_type", "locationType", default=""
        )).strip().casefold()

    def suggestion_id(item):
        # Deliberately excludes generic `id`.
        return first_value(item, "entity_id", "entityId")

    def normalized_name(value):
        value = value.strip().casefold()
        value = re.sub(r"[,\s]+india$", "", value).strip()
        return re.sub(r"\s+", " ", value)

    requested = normalized_name(city_query)

    # Never substitute an unrelated suggestion for the requested location.
    exact_city = [
        item for item in unique
        if suggestion_type(item) == "city"
        and normalized_name(suggestion_name(item)) == requested
    ]
    exact_named = [
        item for item in unique
        if normalized_name(suggestion_name(item)) == requested
    ]
    options = exact_city or exact_named
    if not options:
        returned_names = ", ".join(suggestion_name(item) for item in unique)
        raise RuntimeError(
            f"No matching Zomato location found for {requested_location!r}. "
            f"Returned locations: {returned_names}. Refusing to select another city."
        )
    if len(options) > 1:
        raise RuntimeError(
            f"Multiple Zomato locations match {requested_location!r}; "
            "use a more specific location or restaurant-listing URL."
        )

    log("\nMatching locations:")
    for index, item in enumerate(options, 1):
        log(
            f"  {index}. {suggestion_name(item)} | "
            f"type={suggestion_type(item) or 'unknown'} | "
            f"entity_id={suggestion_id(item)}"
        )

    if exact_city:
        selected = exact_city[0]
        log("Automatically selected the exact city-level match.")
    elif len(options) == 1:
        selected = options[0]
        log("Automatically selected the only valid location.")

    entity_id = suggestion_id(selected)
    place = geocoded_city_place(selected)
    entity_type = first_value(
        selected, "entity_type", "entityType", "location_type", "locationType", default="city"
    )
    lat = first_value(selected, "entity_latitude", "latitude", "lat", default="0")
    lon = first_value(selected, "entity_longitude", "longitude", "lon", "lng", default="0")
    title = suggestion_name(selected)

    if place:
        entity_id = 0
        entity_type = "geocode"
        lat, lon = place["latitude"], place["longitude"]

    if entity_id in (None, "", 0, "0") and not place:
        raise RuntimeError(
            "Selected suggestion has no valid entity_id. This should not happen; "
            "the candidate filter rejected such results."
        )

    get_params = {
        "lat": lat,
        "lon": lon,
        "entity_id": entity_id,
        "entity_type": entity_type,
        "userDefinedLatitude": lat,
        "userDefinedLongitude": lon,
        "placeId": first_value(selected, "place_id", "placeId", default="0"),
        "placeType": first_value(selected, "place_type", "placeType", default=""),
        "placeName": first_value(selected, "place_name", "placeName", default=""),
        "cellId": first_value(selected, "cell_id", "cellId", default="0"),
        "addressId": first_value(selected, "address_id", "addressId", default="0"),
        "isOrderLocation": first_value(selected, "is_order_location", "isOrderLocation", default=1),
        "forceEntityName": title,
        "res_id": 0,
        "pageType": "search",
        "persist": "true",
    }
    if place:
        get_params.update({
            "placeId": place["place_id"],
            "placeType": place["place_type"],
            "placeName": place.get("place_name", title),
        })
    selected_response = request_json(
        session, "GET", LOCATION_GET_URL,
        params=get_params,
        headers={"referer": BASE_URL + "/" + city_url_slug(city_query)},
    )
    details = selected_response.get("locationDetails", {}) if isinstance(selected_response, dict) else {}
    if not isinstance(details, dict) or not details.get("entityId"):
        with open("location_get_response.json", "w", encoding="utf-8") as handle:
            json.dump(selected_response, handle, ensure_ascii=False, indent=2)
        raise RuntimeError("City selection did not return locationDetails.entityId.")

    city_name = first_value(details, "cityName", default=city_query)
    if (
        (not place and (
            str(details["entityId"]) != str(entity_id)
            or str(details.get("entityType", "")).strip().casefold()
            != str(entity_type).strip().casefold()
        ))
        or (place and (
            details.get("placeId") != place["place_id"]
            or not details.get("cityName")
            or not details.get("cityId")
        ))
        or (
            (suggestion_type(selected) == "city" or place)
            and city_url_slug(normalized_name(str(city_name)))
            != city_url_slug(requested)
        )
    ):
        raise RuntimeError(
            f"Zomato location mismatch: requested {requested_location!r}, "
            f"but location selection returned {city_name!r} "
            f"(entity {details['entityId']}). Refusing to scrape another location."
        )
    city = {
        "city_name": city_name,
        "city_id": first_value(details, "cityId", default=details.get("entityId")),
        "country_id": first_value(details, "countryId", default=1),
        "country_name": first_value(details, "countryName", default="India"),
        "entity_id": details.get("entityId"),
        "entity_type": first_value(details, "entityType", default="city"),
        "latitude": first_value(details, "latitude", default=lat),
        "longitude": first_value(details, "longitude", default=lon),
        "user_defined_latitude": first_value(details, "userDefinedLatitude", default=lat),
        "user_defined_longitude": first_value(details, "userDefinedLongitude", default=lon),
        "place_id": str(first_value(details, "placeId", default="0")),
        "cell_id": str(first_value(details, "cellId", default="0")),
        "delivery_subzone_id": first_value(details, "deliverySubzoneId", default=0),
        "place_type": first_value(details, "placeType", default=""),
        "place_name": first_value(details, "placeName", default=city_name),
        "display_title": first_value(details, "displayTitle", default=city_name),
        "fetch_from_google": bool(details.get("fetchFromGoogle", False)),
        "fetched_from_cookie": bool(details.get("fetchedFromCookie", False)),
        "o2_serviceable": bool(details.get("o2Serviceable", True)),
        "is_o2_city": bool(details.get("isO2City", True)),
    }

    session.headers["referer"] = (
        f"{BASE_URL}/{city_url_slug(city_name)}/restaurants?category=2"
    )
    cookie_updates = {
        "fbcity": city.get("city_id"),
        "ltv": first_value(details, "ltv", default=city.get("city_id")),
        "lty": first_value(details, "lty", default=city.get("entity_type", "city")),
    }
    for key, value in cookie_updates.items():
        if value not in (None, ""):
            session.cookies.set(key, str(value), domain="www.zomato.com")

    city["page_path"] = plan.get("page_path", "")
    city["requested_location"] = requested_location
    city["requested_display_title"] = plan.get("display_title", "")
    if plan.get("display_title"):
        city["display_title"] = plan["display_title"]
        city["entity_name"] = plan["display_title"]
        city["order_location_name"] = plan["display_title"]
    log(
        f"Selected city: {city_name} | cityId={city['city_id']} | "
        f"entityId={city['entity_id']} | entityType={city['entity_type']}"
    )
    return city
