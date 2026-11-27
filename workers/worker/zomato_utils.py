"""Common Zomato parsing and formatting utilities."""

import html
import json
import re


def parse_json(value):
    if isinstance(value, dict):
        return value
    if isinstance(value, str) and value:
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return {}
    return {}


def clean(value):
    """Convert HTML/text/list values to a clean, comma-separated cell value."""
    if value is None:
        return ""
    if isinstance(value, dict):
        # Common API wrappers for displayable values.
        for key in ("text", "name", "title", "value", "phoneStr", "timing"):
            if value.get(key) not in (None, ""):
                return clean(value[key])
        return ""
    if isinstance(value, (list, tuple, set)):
        parts = []
        for item in value:
            part = clean(item)
            if part and part not in parts:
                parts.append(part)
        return ", ".join(parts)
    text = html.unescape(str(value))
    text = re.sub(r"<br\s*/?>", ", ", text, flags=re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def slugify(value):
    return re.sub(r"[^a-z0-9]+", "-", value.strip().lower()).strip("-")


def city_url_slug(city_name):
    """Map resolved display names to Zomato's canonical city URL slugs."""
    normalized = slugify(city_name)
    aliases = {
        "bengaluru": "bangalore",
    }
    return aliases.get(normalized, normalized)


def first_value(obj, *keys, default=None):
    if not isinstance(obj, dict):
        return default
    for key in keys:
        value = obj.get(key)
        if value not in (None, ""):
            return value
    return default


def normalize_rating(value):
    if isinstance(value, dict):
        for key in (
            "aggregate_rating",
            "rating_text",
            "rating",
            "ratingValue",
            "value",
            "text",
        ):
            candidate = value.get(key)
            if candidate not in (None, "", 0, "0", "-"):
                return clean(candidate)
        return clean(value.get("rating_subtitle") or "")
    return clean(value)


def normalize_location_key(value):
    text = re.sub(r"https?://[^\s]+", "", str(value or ""), flags=re.I)
    text = re.sub(r"[^\w\s]", " ", text.lower())
    return re.sub(r"\s+", " ", text).strip()


def recursive_find(obj, wanted_keys):
    if isinstance(obj, dict):
        for key in wanted_keys:
            value = obj.get(key)
            if value not in (None, "", [], {}):
                return value
        for value in obj.values():
            result = recursive_find(value, wanted_keys)
            if result not in (None, "", [], {}):
                return result
    elif isinstance(obj, list):
        for value in obj:
            result = recursive_find(value, wanted_keys)
            if result not in (None, "", [], {}):
                return result
    return None


def page_sections(data):
    page = data.get("page_data") if isinstance(data.get("page_data"), dict) else data
    return page.get("sections", {}) if isinstance(page, dict) else {}
