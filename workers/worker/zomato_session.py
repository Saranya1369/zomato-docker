"""Zomato cookie and HTTP session management."""

import os
from datetime import datetime, timezone
from pathlib import Path

import requests

BASE_URL = "https://www.zomato.com"


def log(message):
    print(message, flush=True)


COOKIE_FILE = Path(__file__).resolve().with_name("cookies.txt")


COOKIE_HEADER = os.getenv("ZOMATO_COOKIE_HEADER", "")


CSRF_TOKEN = os.getenv("ZOMATO_CSRF_TOKEN", "")


AUTH_COOKIE_NAMES = ("csrf", "zat", "ttaz")


WEBROUTES_HEADERS = {
    "priority": "u=1, i",
    "sec-ch-ua": '"Not-A.Brand";v="99", "Google Chrome";v="157", "Chromium";v="157"',
    "sec-ch-ua-mobile": "?0",
    "sec-ch-ua-platform": '"Linux"',
    "sec-fetch-dest": "empty",
    "sec-fetch-mode": "cors",
    "sec-fetch-site": "same-origin",
}


def parse_cookie_header(raw):
    cookies = {}
    for item in raw.split(";"):
        item = item.strip()
        if "=" in item:
            key, value = item.split("=", 1)
            cookies[key.strip()] = value.strip()
    return cookies


def load_cookie_file():
    """Read a Cookie header and optional x-zomato-csrft line from cookies.txt."""
    if not COOKIE_FILE.is_file():
        return "", ""

    raw_cookie = ""
    csrf_header = ""
    for raw_line in COOKIE_FILE.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.lower().startswith("cookie:"):
            raw_cookie = line.split(":", 1)[1].strip()
        elif line.lower().startswith("x-zomato-csrft:"):
            csrf_header = line.split(":", 1)[1].strip()
        elif "=" in line and not raw_cookie:
            raw_cookie = line
    return raw_cookie, csrf_header


def _set_session_header(session, key, value):
    headers = getattr(session, "headers", None)
    if isinstance(headers, dict):
        headers[key] = value
    elif headers is not None and hasattr(headers, "update"):
        headers.update({key: value})


def _get_session_header(session, key, default=None):
    headers = getattr(session, "headers", None)
    if isinstance(headers, dict):
        return headers.get(key, default)
    return default


def _cookie_value(jar, name):
    """Read a cookie value without raising when a jar has duplicate names.

    Requests raises CookieConflictError for `jar.get(name)` when the same name
    is stored for more than one domain/path. Zomato sets its own `csrf` cookie
    on some responses, so a jar seeded from cookies.txt can legitimately have
    two of them.
    """
    if jar is None:
        return None
    try:
        value = jar.get(name)
        if isinstance(value, str) and value:
            return value
    except Exception:
        pass
    try:
        for item in jar:
            if isinstance(item, dict):
                value = item.get(name)
            else:
                if getattr(item, "name", None) != name:
                    continue
                value = getattr(item, "value", None)
            if isinstance(value, str) and value:
                return value
    except Exception:
        pass
    return None


def sync_csrf_header(session):
    """Keep x-zomato-csrft aligned with the session's current csrf cookie."""
    token = _cookie_value(getattr(session, "cookies", None), "csrf")
    if not isinstance(token, str) or not token:
        return False
    _set_session_header(session, "x-zomato-csrft", token)
    return True


def warn_auth_cookies(cookies, source):
    """Warn about missing/expired auth cookies using names only, never values."""
    missing = [name for name in AUTH_COOKIE_NAMES if name not in cookies]
    if missing:
        log(
            f"   Warning: {source} is missing cookies {missing}. Zomato may reject "
            "review pages after the first five; paste the full logged-in Cookie header "
            "(including zat/ttaz) and refresh cookies.txt."
        )
    expiry = cookies.get("ttaz")
    if expiry not in (None, ""):
        try:
            expires_at = datetime.fromtimestamp(int(expiry), timezone.utc)
        except (TypeError, ValueError, OverflowError, OSError):
            expires_at = None
        if expires_at and expires_at <= datetime.now(timezone.utc):
            log("   Warning: the 'ttaz' auth token in the cookie header has expired; refresh cookies.txt.")


def create_session():
    raw = COOKIE_HEADER.strip()
    file_csrf = ""
    if not raw:
        raw, file_csrf = load_cookie_file()

    if not raw:
        raise RuntimeError(
            f"No Cookie header found. Create {COOKIE_FILE} in the worker directory "
            "and paste your complete browser Cookie request-header value into it."
        )

    if raw.lower().startswith("cookie:"):
        raw = raw.split(":", 1)[1].strip()

    cookie_values = parse_cookie_header(raw)
    cookie_csrf = str(cookie_values.get("csrf") or "").strip()
    if file_csrf.strip() and cookie_csrf and file_csrf.strip() != cookie_csrf:
        log("   Warning: the x-zomato-csrft line differs from the csrf cookie; using the cookie value.")
    if CSRF_TOKEN.strip() and cookie_csrf and CSRF_TOKEN.strip() != cookie_csrf:
        log("   Warning: ZOMATO_CSRF_TOKEN differs from the csrf cookie; using the cookie value.")
    csrf = cookie_csrf or CSRF_TOKEN.strip() or file_csrf.strip()
    if not csrf:
        raise RuntimeError(
            "No CSRF token found. Include the csrf cookie in cookies.txt or add "
            "a separate line: x-zomato-csrft: YOUR_MATCHING_TOKEN"
        )

    source = "ZOMATO_COOKIE_HEADER" if COOKIE_HEADER.strip() else str(COOKIE_FILE)
    warn_auth_cookies(cookie_values, source)

    session = requests.Session()
    session.cookies.update(cookie_values)
    session.headers.update({
        "accept": "*/*",
        "accept-language": "en-GB,en-US;q=0.9,en;q=0.8",
        "content-type": "application/json",
        "origin": BASE_URL,
        "user-agent": os.getenv(
            "ZOMATO_USER_AGENT",
            "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/157.0.0.0 Safari/537.36",
        ),
        "x-zomato-csrft": csrf,
        **WEBROUTES_HEADERS,
    })
    log(f"Loaded {len(cookie_values)} cookies from {source}")
    return session


def refresh_session_cookies(session):
    """Reload cookies.txt into the existing Requests session after a 401/403.

    Never prompt for input here: embedded RQ workers run in background threads
    inside runserver, where a prompt would block the whole worker forever.
    """
    log("Zomato rejected the session (HTTP 401/403); reloading cookies.txt and retrying once.")

    raw_cookie, file_csrf = load_cookie_file()
    if not raw_cookie:
        raise PermissionError("cookies.txt is empty; update it with a fresh Cookie header and retry.")

    if raw_cookie.lower().startswith("cookie:"):
        raw_cookie = raw_cookie.split(":", 1)[1].strip()

    cookie_values = parse_cookie_header(raw_cookie)
    csrf = (
        str(cookie_values.get("csrf") or "").strip()
        or file_csrf.strip()
        or _cookie_value(getattr(session, "cookies", None), "csrf")
        or ""
    )
    if not csrf:
        raise PermissionError(
            "No matching CSRF token found in cookies.txt. Add the csrf cookie "
            "or a separate x-zomato-csrft: line."
        )

    if hasattr(session.cookies, "clear"):
        session.cookies.clear()
    session.cookies.update(cookie_values)
    _set_session_header(session, "x-zomato-csrft", str(csrf))
    sync_csrf_header(session)
    warn_auth_cookies(cookie_values, "cookies.txt")
    log(f"Reloaded {len(cookie_values)} cookies. Retrying the interrupted request once.")
    return True
