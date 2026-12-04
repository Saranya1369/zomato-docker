"""HTTP requests, response handling and network retries."""

import os
import re
import threading
import time
from datetime import datetime, timezone

import requests

from .zomato_session import (
    AUTH_COOKIE_NAMES,
    COOKIE_FILE,
    _cookie_value,
    sync_csrf_header,
    refresh_session_cookies,
    log,
)


REQUEST_TIMEOUT = int(os.getenv("REQUEST_TIMEOUT", "30"))


REQUEST_THROTTLE = float(os.getenv("REQUEST_THROTTLE", "0"))


STATUS_RETRIES = int(os.getenv("STATUS_RETRIES", "2"))


STATUS_RETRY_DELAY = float(os.getenv("STATUS_RETRY_DELAY", "3"))


AUTH_RETRIES = int(os.getenv("AUTH_RETRIES", "4"))


AUTH_RETRY_DELAY = float(os.getenv("AUTH_RETRY_DELAY", "5"))


RETRYABLE_STATUSES = tuple(
    int(code) for code in os.getenv("RETRYABLE_STATUSES", "429,500,502,503,504").split(",") if code.strip()
)


_REQUEST_LOCK = threading.Lock()


_LAST_REQUEST_AT = [0.0]


def save_bad_response(response, label):
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    filename = f"zomato_{label}_{timestamp}.html"
    with open(filename, "w", encoding="utf-8") as handle:
        handle.write(response.text or "")
    return filename


def response_hint(response):
    content_type = response.headers.get("Content-Type", "")
    text = response.text or ""
    sample = re.sub(r"\s+", " ", text[:300]).strip()
    if "<html" in text[:1000].lower():
        return f"HTML page (content-type={content_type or 'unknown'}): {sample[:180]}"
    return f"content-type={content_type or 'unknown'}: {sample[:180]}"


def _throttled_request(session, method, url, **kwargs):
    """Serialize webroutes calls so parallel workers do not trip bot checks."""
    with _REQUEST_LOCK:
        delay = REQUEST_THROTTLE - (time.monotonic() - _LAST_REQUEST_AT[0])
        if delay > 0:
            time.sleep(delay)
        _LAST_REQUEST_AT[0] = time.monotonic()
        return session.request(method, url, timeout=REQUEST_TIMEOUT, **kwargs)


def _request_with_network_retries(session, method, url, retries, delay, **kwargs):
    """Retry transient connection drops and timeouts before giving up."""
    for attempt in range(retries + 1):
        try:
            return _throttled_request(session, method, url, **kwargs)
        except (
            requests.ConnectionError,
            requests.Timeout,
            requests.exceptions.ChunkedEncodingError,
        ) as exc:
            if attempt >= retries:
                raise
            wait = min(delay * (2 ** attempt), 60)
            log(
                f"      Network error from {url}: {type(exc).__name__}: {exc}; "
                f"retrying in {wait:.0f}s ({attempt + 1}/{retries})..."
            )
            time.sleep(wait)


def _auth_cookie_values(session):
    jar = getattr(session, "cookies", None)
    if jar is None or not hasattr(jar, "get"):
        return ()
    return tuple(_cookie_value(jar, name) for name in AUTH_COOKIE_NAMES)


def request_json(session, method, url, **kwargs):
    # If the session expires mid-run, reload cookies.txt and retry. For
    # rate-limited/auth-gated pages callers can pass higher retry counts so a
    # page resumes instead of going partial.
    sync_csrf_header(session)
    auth_retries = int(kwargs.pop("auth_retries", AUTH_RETRIES))
    auth_retry_delay = float(kwargs.pop("auth_retry_delay", AUTH_RETRY_DELAY))
    status_retries = int(kwargs.pop("status_retries", STATUS_RETRIES))
    status_retry_delay = float(kwargs.pop("status_retry_delay", STATUS_RETRY_DELAY))
    retry_statuses = tuple(kwargs.pop("retry_statuses", RETRYABLE_STATUSES))

    response = _request_with_network_retries(
        session, method, url, status_retries, status_retry_delay, **kwargs
    )
    auth_attempt = 0
    retry_attempt = 0
    while True:
        while response.status_code in (401, 403) and auth_attempt < auth_retries:
            if auth_retry_delay:
                log(f"      Auth rejected (HTTP {response.status_code}); waiting {auth_retry_delay:.0f}s, reloading cookies.txt and retrying ({auth_attempt + 1}/{auth_retries})...")
                time.sleep(auth_retry_delay)
            before = _auth_cookie_values(session)
            refresh_session_cookies(session)
            if auth_attempt and _auth_cookie_values(session) == before:
                log(
                    "      cookies.txt still has the same rejected csrf/zat; "
                    "a fresh browser login is required."
                )
                break
            response = _request_with_network_retries(
                session, method, url, status_retries, status_retry_delay, **kwargs
            )
            auth_attempt += 1

        if response.status_code not in retry_statuses or retry_attempt >= status_retries:
            break
        wait = min(status_retry_delay * (2 ** retry_attempt), 60)
        log(
            f"      Zomato returned HTTP {response.status_code}; retrying in {wait:.0f}s "
            f"({retry_attempt + 1}/{status_retries})..."
        )
        time.sleep(wait)
        response = _request_with_network_retries(
            session, method, url, status_retries, status_retry_delay, **kwargs
        )
        retry_attempt += 1

    if response.status_code in (401, 403):
        error = PermissionError(
            f"HTTP {response.status_code} after {auth_attempt} auth retr{'y' if auth_attempt == 1 else 'ies'} "
            "reloading cookies.txt. Zomato is still rejecting this endpoint/session. "
            "Clear Zomato site cookies in your browser, log in again, click Load more on a "
            "reviews page, and paste the fresh full Cookie header (including zat/ttaz) into "
            f"{COOKIE_FILE}. Set ZOMATO_USER_AGENT to your browser's exact user-agent if it still rejects."
        )
        error.response = response
        raise error
    if response.status_code in retry_statuses:
        filename = save_bad_response(response, f"retryable_{response.status_code}")
        raise requests.HTTPError(
            f"HTTP {response.status_code} from {url} after {status_retries} retries. "
            f"Saved response to {filename}. {response_hint(response)}",
            response=response,
        )
    try:
        response.raise_for_status()
    except requests.HTTPError as exc:
        filename = save_bad_response(response, f"http_{response.status_code}")
        raise requests.HTTPError(
            f"HTTP {response.status_code} from {url}. Saved response to {filename}. "
            f"{response_hint(response)}",
            response=response,
        ) from exc
    try:
        return response.json()
    except ValueError:
        filename = save_bad_response(response, "non_json")
        raise RuntimeError(
            f"Expected JSON from {url} but received non-JSON content. "
            f"Saved response to {filename}. {response_hint(response)}"
        )
