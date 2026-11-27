"""Compatibility interface for the Zomato scraping modules.

Actual scraping implementations live in their respective modules.
"""

import os

from .zomato_reviews import (
    REVIEWS_URL,
    REVIEW_PAGE_DELAY,
    EMPTY_REVIEW_PAGE_RETRIES,
    MAX_REVIEW_PAGES,
    REVIEW_AUTH_DIAGNOSTIC_FILE,
    write_reviews_auth_diagnostic,
    _review_page_end,
    _find_review_section,
    _review_entities,
    extract_review_items,
    extract_review_texts,
    fetch_review_page,
    extract_reviews,
)

from .zomato_details import (
    GET_PAGE_URL,
    get_page,
    _normalise_key,
    _format_hours_value,
    extract_opening_hours,
    restaurant_details,
)

from .zomato_discovery import (
    SEARCH_URL,
    PAGINATION_DELAY,
    initial_search_context,
    extract_search_context_from_html,
    make_filters,
    make_search_payload,
    normalize_search_metadata,
    next_search_metadata,
    search_meta,
    search_cards,
    card_to_restaurant,
    discover_restaurants,
)

from .zomato_utils import page_sections

from .zomato_location import (
    LOCATION_PRESETS,
    recursive_candidates,
    location_request_plan,
    geocoded_city_place,
    resolve_city,
)

from .zomato_http import (
    REQUEST_TIMEOUT,
    REQUEST_THROTTLE,
    STATUS_RETRIES,
    STATUS_RETRY_DELAY,
    AUTH_RETRIES,
    AUTH_RETRY_DELAY,
    RETRYABLE_STATUSES,
    _REQUEST_LOCK,
    _LAST_REQUEST_AT,
    save_bad_response,
    response_hint,
    _throttled_request,
    _request_with_network_retries,
    _auth_cookie_values,
    request_json,
)

from .zomato_session import (
    COOKIE_FILE,
    COOKIE_HEADER,
    CSRF_TOKEN,
    AUTH_COOKIE_NAMES,
    WEBROUTES_HEADERS,
    parse_cookie_header,
    load_cookie_file,
    _set_session_header,
    _get_session_header,
    _cookie_value,
    sync_csrf_header,
    warn_auth_cookies,
    create_session,
    refresh_session_cookies,
)

from .zomato_utils import (
    parse_json,
    clean,
    slugify,
    city_url_slug,
    first_value,
    normalize_rating,
    normalize_location_key,
    recursive_find,
)

from .zomato_session import BASE_URL, log
from .zomato_location import LOCATION_SEARCH_URL, LOCATION_GET_URL

REQUEST_DELAY = float(os.getenv("REQUEST_DELAY", "0.2"))
MAX_RESTAURANTS = int(os.getenv("MAX_RESTAURANTS", "0"))
