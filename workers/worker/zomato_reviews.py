"""Review extraction, pagination and page-level retrieval."""

import os
import json
import re
import time
from urllib.parse import urljoin, urlparse

from .zomato_session import (
    BASE_URL,
    AUTH_COOKIE_NAMES,
    _cookie_value,
    _get_session_header,
    sync_csrf_header,
    refresh_session_cookies,
    log,
)

from .zomato_http import request_json
from .zomato_details import get_page

from .zomato_utils import (
    clean,
    first_value,
    page_sections,
)


REVIEWS_URL = BASE_URL + "/webroutes/reviews/loadMore"


REVIEW_PAGE_DELAY = float(os.getenv("REVIEW_PAGE_DELAY", "0.5"))


EMPTY_REVIEW_PAGE_RETRIES = int(os.getenv("EMPTY_REVIEW_PAGE_RETRIES", "3"))


MAX_REVIEW_PAGES = int(os.getenv("MAX_REVIEW_PAGES", "0"))


REVIEW_AUTH_DIAGNOSTIC_FILE = "reviews_auth_failure.json"


def write_reviews_auth_diagnostic(page, session, response=None, error=None):
    """Save a redacted snapshot of a rejected review page for debugging."""
    jar = getattr(session, "cookies", None)
    names = sorted(str(name) for name in jar.keys()) if hasattr(jar, "keys") else []
    headers = getattr(response, "headers", None) or {}
    set_cookie_names = []
    if hasattr(headers, "getlist"):
        for raw in headers.getlist("Set-Cookie"):
            if "=" in raw:
                set_cookie_names.append(raw.split("=", 1)[0].strip())
    csrf_cookie = _cookie_value(jar, "csrf")
    csrf_header = _get_session_header(session, "x-zomato-csrft")
    payload = {
        "page": page,
        "url": REVIEWS_URL,
        "error": str(error) if error else "",
        "status_code": getattr(response, "status_code", None),
        "content_type": headers.get("Content-Type", "") if hasattr(headers, "get") else "",
        "set_cookie_names": set_cookie_names,
        "cookies_present": names,
        "missing_auth_cookies": [name for name in AUTH_COOKIE_NAMES if name not in names],
        "csrf_header_matches_cookie": (
            isinstance(csrf_cookie, str) and isinstance(csrf_header, str)
            and csrf_cookie == csrf_header
        ),
        "body_sample": (getattr(response, "text", "") or "")[:500],
    }
    with open(REVIEW_AUTH_DIAGNOSTIC_FILE, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2, ensure_ascii=False)
    return REVIEW_AUTH_DIAGNOSTIC_FILE


def _review_page_end(section):
    label = clean(section.get("pageReviewsText", ""))
    match = re.search(r"Showing\s+[\d,]+\s*-\s*([\d,]+)\s+of\s", label, re.I)
    return int(match.group(1).replace(",", "")) if match else None


def _find_review_section(data):
    """Find SECTION_REVIEWS even when Zomato nests it under page_data."""
    if isinstance(data, dict):
        sections = page_sections(data)
        section = sections.get("SECTION_REVIEWS")
        if isinstance(section, dict):
            return section
        for value in data.values():
            found = _find_review_section(value)
            if found:
                return found
    elif isinstance(data, list):
        for value in data:
            found = _find_review_section(value)
            if found:
                return found
    return {}


def _review_entities(data):
    """Locate the REVIEWS entity map in Zomato's response."""
    if isinstance(data, dict):
        entities = data.get("entities")
        if isinstance(entities, dict) and "REVIEWS" in entities:
            return entities.get("REVIEWS") or {}
        for value in data.values():
            found = _review_entities(value)
            if found:
                return found
    elif isinstance(data, list):
        for value in data:
            found = _review_entities(value)
            if found:
                return found
    return {}


def extract_review_items(data):
    """
    Return [(review_id, reviewText), ...] plus the SECTION_REVIEWS metadata.

    Supports the usual sections/entities response and nested response layouts.
    Only reviewText is stored in MongoDB; IDs are used internally for
    pagination deduplication and are never added to the MongoDB schema.
    """
    section = _find_review_section(data)
    ids = []

    def collect_ids(node):
        if isinstance(node, dict):
            entity_ids = node.get("entity_ids")
            if isinstance(entity_ids, list):
                ids.extend(str(value) for value in entity_ids)
            for value in node.values():
                collect_ids(value)
        elif isinstance(node, list):
            for value in node:
                collect_ids(value)

    collect_ids(section.get("entities", []))
    entities = _review_entities(data)

    items = []
    if isinstance(entities, dict):
        for review_id in ids:
            review = entities.get(str(review_id), {})
            if isinstance(review, dict):
                # Track every review ID for pagination, even when reviewText is
                # blank. Only non-empty reviewText values are stored in MongoDB.
                text = clean(review.get("reviewText"))
                items.append((str(review_id), text))
    elif isinstance(entities, list):
        for index, review in enumerate(entities):
            if isinstance(review, dict):
                review_id = first_value(
                    review, "reviewId", "review_id", "id", default=str(index)
                )
                # Retain the ID even for an empty reviewText so pagination
                # does not stop just because a page contains textless reviews.
                text = clean(review.get("reviewText"))
                items.append((str(review_id), text))

    # Some response variants include review objects directly in the section.
    if not items:
        def walk_for_reviews(node):
            found = []
            if isinstance(node, dict):
                if "reviewText" in node:
                    text = clean(node.get("reviewText"))
                    review_id = first_value(
                        node, "reviewId", "review_id", "id",
                        default=f"text:{text[:80]}"
                    )
                    found.append((str(review_id), text))
                for value in node.values():
                    found.extend(walk_for_reviews(value))
            elif isinstance(node, list):
                for value in node:
                    found.extend(walk_for_reviews(value))
            return found

        items = walk_for_reviews(section)

    # Preserve order while removing repeated IDs within one response.
    deduped = []
    seen = set()
    for review_id, text in items:
        if review_id not in seen:
            seen.add(review_id)
            deduped.append((review_id, text))
    return deduped, section


def extract_review_texts(data):
    """Compatibility wrapper used by any other existing code."""
    items, section = extract_review_items(data)
    return [text for _, text in items], section


def fetch_review_page(session, restaurant, page):
    """Fetch exactly one review page for a targeted failed-page retry."""
    page = int(page)
    path = urlparse(restaurant["restaurant_url"]).path.rstrip("/")
    if path.endswith("/info"):
        path = path[:-5]
    review_path = path + "/reviews"
    request_kwargs = {
        "params": {
            "sort": "dd", "filter": "reviews-dining",
            "res_id": str(restaurant.get("restaurant_id") or ""),
            "page": str(page),
        },
        "headers": {"referer": urljoin(BASE_URL, review_path)},
        "auth_retries": 0,
        "auth_retry_delay": 0,
    }
    try:
        data = request_json(session, "GET", REVIEWS_URL, **request_kwargs)
    except PermissionError as exc:
        log("      Review page auth rejected; reloading cookies, resyncing CSRF and retrying once.")
        refresh_session_cookies(session)
        sync_csrf_header(session)
        write_reviews_auth_diagnostic(
            page, session, response=getattr(exc, "response", None), error=exc
        )
        time.sleep(REVIEW_PAGE_DELAY)
        data = request_json(session, "GET", REVIEWS_URL, **request_kwargs)

    items, section = extract_review_items(data)
    try:
        response_page = int(section.get("currentPage", page) or page)
        next_page = max(page + 1, response_page + 1)
    except (TypeError, ValueError):
        next_page = page + 1
    label = clean(section.get("pageReviewsText", ""))
    match = re.search(r"of\s+([\d,]+)\s+reviews", label, re.I)
    total_reviews = int(match.group(1).replace(",", "")) if match else 0
    return items, next_page, total_reviews


def extract_reviews(
    session, restaurant, stop_check=None, max_reviews=None,
    start_page=2, already_saved_count=0, on_page=None, on_progress=None,
    on_page_error=None,
):
    """Fetch every available review page.

    ``on_page(page, items, total_reviews, next_page)`` is called after each
    successful page. The callback must persist the page idempotently and may
    return the number of unique review IDs saved so far. ``start_page`` and
    ``already_saved_count`` allow a restarted job to resume from its checkpoint.
    ``max_reviews=None`` means no review cap.
    """
    path = urlparse(restaurant["restaurant_url"]).path.rstrip("/")
    if path.endswith("/info"):
        path = path[:-5]
    review_path = path + "/reviews"

    if on_progress:
        on_progress("Fetching reviews", 1)
    try:
        first = get_page(session, review_path)
    except PermissionError as exc:
        diagnostic = write_reviews_auth_diagnostic(
            1, session, response=getattr(exc, "response", None), error=exc
        )
        log(f"      Review page 1 auth failed: {exc}")
        log(f"      Saved auth diagnostic to {diagnostic}; resume from page 1.")
        if on_page_error:
            on_page_error(1, exc, "partial_401_403")
        return "", 0, "partial_401_403"
    except Exception as exc:
        if on_page_error:
            on_page_error(1, exc, "partial_error")
        return "", 0, "partial_error"
    try:
        first_items, section = extract_review_items(first)
    except Exception as exc:
        if on_page_error:
            on_page_error(1, exc, "partial_error")
        return "", 0, "partial_error"
    label = clean(section.get("pageReviewsText", ""))
    match = re.search(r"of\s+([\d,]+)\s+reviews", label, re.I)
    total_reviews = int(match.group(1).replace(",", "")) if match else 0

    try:
        current_page = int(section.get("currentPage", 1) or 1)
    except (TypeError, ValueError):
        current_page = 1
    try:
        declared_pages = int(section.get("numberOfPages", 1) or 1)
    except (TypeError, ValueError):
        declared_pages = 1

    # A one-page response with no review items and no reported total is a
    # legitimate "no reviews" result, not a pagination failure. Persist the
    # empty first page checkpoint and finish without requesting page 2.
    if not first_items and total_reviews == 0 and declared_pages <= 1 and current_page <= 1:
        if on_page:
            on_page(current_page, first_items, total_reviews, current_page + 1)
        log("      No review items are available for this restaurant.")
        return "", 0, "complete"

    # A fresh run saves page 1. A resumed run re-reads page 1 only to recover
    # the current API total, while the durable Mongo checkpoint prevents replay
    # of the pages already committed.
    seen_ids = set()
    all_items = []
    for review_id, text in first_items:
        if review_id not in seen_ids:
            seen_ids.add(review_id)
            all_items.append((review_id, text))

    processed_count = int(already_saved_count or 0)
    resume_page = max(int(start_page or 2), current_page + 1)
    stale_checkpoint = False
    if total_reviews and resume_page > 2 and processed_count < (resume_page - 1) * 5:
        stale_checkpoint = True
        log(
            "      Checkpoint page is ahead of the saved reviews; restarting from page 2 "
            "to recover reviews skipped by an earlier run."
        )
        resume_page = 2
    if resume_page <= current_page + 1 and processed_count == 0 and on_page:
        processed_count = on_page(current_page, first_items, total_reviews, current_page + 1)
        processed_count = int(processed_count or len(seen_ids))

    first_page_end = _review_page_end(section)
    reached_last_page = bool(
        total_reviews and first_page_end and first_page_end >= total_reviews
        and current_page >= declared_pages and not stale_checkpoint
    )
    if reached_last_page:
        first_texts = [text for _, text in all_items if text]
        return ", ".join(first_texts), total_reviews, "complete"

    log(
        f"      Reviews: first page {len(first_items)} items; "
        f"API declares {declared_pages} page(s); total label={total_reviews or 'unknown'}; "
        f"resume page={resume_page}; already saved={processed_count}"
    )

    status = "complete"
    page = resume_page
    pages_requested = 1
    empty_pages = 0
    data = None

    def load_review_page(page_number):
        request_kwargs = {
            "params": {
                "sort": "dd", "filter": "reviews-dining",
                "res_id": str(restaurant.get("restaurant_id") or ""),
                "page": str(page_number),
            },
            "headers": {"referer": urljoin(BASE_URL, review_path)},
            "auth_retries": 0,
            "auth_retry_delay": 0,
        }
        try:
            return request_json(session, "GET", REVIEWS_URL, **request_kwargs)
        except PermissionError as exc:
            log("      Review page auth rejected; reloading cookies, resyncing CSRF and retrying once.")
            refresh_session_cookies(session)
            sync_csrf_header(session)
            write_reviews_auth_diagnostic(
                page_number, session, response=getattr(exc, "response", None), error=exc
            )
            time.sleep(REVIEW_PAGE_DELAY)
            return request_json(session, "GET", REVIEWS_URL, **request_kwargs)

    while True:
        if stop_check and stop_check():
            status = "cancelled"
            log("      Review extraction cancelled by the dashboard.")
            break
        if max_reviews is not None and processed_count >= max_reviews:
            status = "partial_page_limit"
            log(f"      Review storage limit reached: {max_reviews}")
            break
        if MAX_REVIEW_PAGES and pages_requested >= MAX_REVIEW_PAGES:
            status = "partial_page_limit"
            log(f"      Review page limit reached: {MAX_REVIEW_PAGES}")
            break
        if total_reviews and processed_count >= total_reviews:
            break

        try:
            if on_progress:
                on_progress("Fetching reviews", page)
            data = load_review_page(page)
            more_items, more_section = extract_review_items(data)
            pages_requested += 1

            new_items = []
            for review_id, text in more_items:
                if review_id not in seen_ids:
                    seen_ids.add(review_id)
                    all_items.append((review_id, text))
                    new_items.append((review_id, text))

            log(
                f"      Review page {page}: received={len(more_items)}, "
                f"new_this_run={len(new_items)}"
            )

            try:
                response_page = int(more_section.get("currentPage", page) or page)
                next_page = max(page + 1, response_page + 1)
            except (TypeError, ValueError):
                next_page = page + 1

            has_more = first_value(
                more_section, "hasMore", "has_more", "hasNextPage", default=None
            )
            retry_empty = (
                not new_items
                and has_more is not False
                and has_more != "false"
                and bool(total_reviews)
                and processed_count < total_reviews
                and empty_pages < EMPTY_REVIEW_PAGE_RETRIES
            )
            if on_page:
                # Advance the durable checkpoint when a duplicate-only page is
                # skipped, so a resumed job does not replay it forever.
                checkpoint_next = next_page if (new_items or retry_empty) else page
                processed_count = int(on_page(
                    page, more_items, total_reviews, checkpoint_next
                ) or processed_count)
            else:
                processed_count += len(new_items)

            page_end = _review_page_end(more_section)
            if (
                total_reviews and page_end and page_end >= total_reviews
                and response_page >= declared_pages
            ):
                reached_last_page = True
                break

            if total_reviews and processed_count >= total_reviews:
                break

            if not new_items:
                if has_more is False or has_more == "false":
                    status = "complete" if (not total_reviews or processed_count >= total_reviews) else "partial_or_text_unavailable"
                elif not total_reviews:
                    status = "complete"
                elif retry_empty:
                    empty_pages += 1
                    log(
                        f"      Review page {page}: no new reviews; skipping to {next_page} "
                        f"({empty_pages}/{EMPTY_REVIEW_PAGE_RETRIES})"
                    )
                    page = next_page
                    time.sleep(REVIEW_PAGE_DELAY)
                    continue
                else:
                    status = "partial_no_new_reviews"
                break

            empty_pages = 0
            page = next_page
            time.sleep(REVIEW_PAGE_DELAY)

        except PermissionError as exc:
            diagnostic = write_reviews_auth_diagnostic(
                page, session, response=getattr(exc, "response", None), error=exc
            )
            log(f"      Review page {page} auth failed after one retry: {exc}")
            log(f"      Saved auth diagnostic to {diagnostic}; resume from page {page}.")
            status = "partial_401_403"
            if on_page_error:
                on_page_error(page, exc, status)
            break
        except Exception as exc:
            log(f"      Review page {page} failed: {exc}")
            status = "partial_error"
            if on_page_error:
                on_page_error(page, exc, status)
            break

    if status == "complete" and total_reviews and not reached_last_page and processed_count < total_reviews:
        status = "partial_or_text_unavailable"
    all_review_texts = [text for _, text in all_items if text]
    return ", ".join(all_review_texts), total_reviews, status
