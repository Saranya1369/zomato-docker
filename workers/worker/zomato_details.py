"""Restaurant details and opening hours extraction."""

import re
from urllib.parse import urljoin, urlparse

from .zomato_session import BASE_URL, log
from .zomato_http import request_json
from .zomato_utils import (
    clean,
    first_value,
    normalize_rating,
    page_sections,
    recursive_find,
)


GET_PAGE_URL = BASE_URL + "/webroutes/getPage"


def get_page(session, page_path):
    return request_json(
        session, "GET", GET_PAGE_URL,
        params={"page_url": page_path, "location": "", "isMobile": "0"},
        headers={"referer": urljoin(BASE_URL, page_path)},
    )


def _normalise_key(value):
    return re.sub(r"[^a-z0-9]", "", str(value).lower())


def _format_hours_value(value):
    """
    Convert common Zomato timing shapes into readable text.
    Supports strings, lists, day->time mappings, and nested day/time objects.
    """
    if value is None or value == "":
        return ""

    if isinstance(value, str):
        return clean(value)

    if isinstance(value, (int, float)):
        return str(value)

    if isinstance(value, list):
        parts = []
        for item in value:
            part = _format_hours_value(item)
            if part and part not in parts:
                parts.append(part)
        return "; ".join(parts)

    if isinstance(value, dict):
        # Prefer explicit display/text fields before trying structured schedules.
        preferred = (
            "text", "timingText", "displayText", "displayValue",
            "openingHours", "opening_hours", "hours", "timings",
            "timing", "value", "label", "title", "description",
        )
        parts = []
        for key in preferred:
            if key in value:
                part = _format_hours_value(value[key])
                if part and part not in parts:
                    parts.append(part)
        if parts:
            return "; ".join(parts)

        # Common shape: {"day": "Monday", "time": "12pm - 11pm"}.
        day = first_value(value, "day", "dayName", "weekday")
        time_value = first_value(
            value, "time", "hours", "timing", "openTime",
            "openingTime", "schedule", "value"
        )
        if day and time_value:
            time_text = _format_hours_value(time_value)
            if time_text:
                return f"{clean(day)}: {time_text}"

        # Common shape: {"Monday": "...", "Tuesday": "..."}.
        day_names = {
            "monday", "tuesday", "wednesday", "thursday",
            "friday", "saturday", "sunday",
        }
        day_parts = []
        for key, item in value.items():
            if _normalise_key(key) in day_names:
                item_text = _format_hours_value(item)
                if item_text:
                    day_parts.append(f"{key}: {item_text}")
        if day_parts:
            return "; ".join(day_parts)

        # Last resort: preserve useful scalar values in an unfamiliar timing
        # object, while excluding IDs and unrelated metadata.
        ignored = {
            "id", "type", "entityid", "resid", "restaurantid",
            "isopen", "open", "closed", "status", "icon",
        }
        for key, item in value.items():
            if _normalise_key(key) in ignored:
                continue
            if isinstance(item, (str, int, float)):
                item_text = clean(item)
            else:
                item_text = _format_hours_value(item)
            if item_text:
                day_parts.append(f"{key}: {item_text}")
        return "; ".join(day_parts)

    return clean(value)


def extract_opening_hours(obj):
    """
    Search the full getPage response, not just four selected sections.
    Zomato has returned timing under different section names and key casing.
    """
    target_keys = {
        "openinghours", "openinghour", "openinghourstext",
        "opening_hours", "timings", "timing", "timingtext",
        "restauranttiming", "restauranttimings", "businesshours",
        "operatinghours", "hours",
    }

    def walk(node):
        if isinstance(node, dict):
            # Check matching keys at this level first.
            for key, value in node.items():
                if _normalise_key(key) in {
                    _normalise_key(item) for item in target_keys
                }:
                    result = _format_hours_value(value)
                    if result:
                        return result
            # Then search nested sections/entities.
            for value in node.values():
                result = walk(value)
                if result:
                    return result
        elif isinstance(node, list):
            for value in node:
                result = walk(value)
                if result:
                    return result
        return ""

    return walk(obj)


def restaurant_details(session, restaurant):
    path = urlparse(restaurant["restaurant_url"]).path.rstrip("/")
    info_path = path if path.endswith("/info") else path + "/info"
    data = get_page(session, info_path)
    sections = page_sections(data)

    contact = sections.get("SECTION_RES_CONTACT", {})
    basic = sections.get("SECTION_BASIC_INFO", {})
    header = sections.get("SECTION_RES_HEADER_DETAILS", {})
    rating_section = sections.get("SECTION_RATING_DATA", {})
    selected = {
        "contact": contact,
        "basic": basic,
        "header": header,
        "rating": rating_section,
    }

    phone = ""
    if isinstance(contact, dict):
        phone_details = contact.get("phoneDetails") or {}
        if isinstance(phone_details, dict):
            phone = clean(phone_details.get("phoneStr"))
    if not phone:
        phone = clean(recursive_find(selected, [
            "phoneStr", "phoneNumber", "mobileNumber", "mobile", "phone"
        ]))

    address = clean(recursive_find(selected, ["address", "formattedAddress"]))
    postal = clean(recursive_find(selected, [
        "zipcode", "zipCode", "postalCode", "pincode", "pinCode"
    ]))

    # First search the complete info response. The previous implementation
    # searched only four sections and could miss timing data elsewhere.
    opening = extract_opening_hours(data)

    # Some restaurant pages expose timings on the main page rather than /info.
    # Use it only when /info contains no opening-hours value.
    if not opening:
        try:
            overview_data = get_page(session, path)
            opening = extract_opening_hours(overview_data)
        except PermissionError:
            raise
        except Exception as exc:
            log(f"    Opening-hours fallback request failed: {exc}")

    cuisine = clean(recursive_find(selected, ["cuisines", "cuisine"]))
    rating = ""
    for section in (basic, header, rating_section, contact):
        candidate = first_value(section, "rating", "aggregateRating", default=None)
        rating = normalize_rating(candidate)
        if rating:
            break
    if not rating:
        rating = normalize_rating(
            recursive_find(
                sections, ["aggregate_rating", "rating_text", "aggregateRating"]
            )
        )
    return {
        "restaurant_id": str(
            recursive_find(data, ["resId", "res_id", "restaurantId", "restaurant_id"])
            or restaurant.get("restaurant_id", "")
            or ""
        ),
        "address": address,
        "postal_code": postal,
        "mobile_number": phone,
        "opening_hours": opening,
        "cuisine": cuisine or restaurant.get("cuisine", ""),
        "rating": rating or restaurant.get("rating", ""),
    }
