"""Loopback-only access to the optional RustXNG extractor."""

import asyncio
import ipaddress
import json
import re
import time
from collections import OrderedDict
from pathlib import Path
from secrets import token_urlsafe
from urllib.parse import urlsplit

import httpx

BASE_URL = "http://127.0.0.1:29483"
INSTALL_ROOT = Path.home() / ".local/share/mydgx/rustxng"
DEFAULT_CHARS = 4_000
MAX_CHARS = 20_000
MAX_REQUEST = 2_048
MAX_UPSTREAM_BYTES = 256 * 1024
READ_ID = re.compile(r"[A-Za-z0-9_-]{32}")
GRANT_TTL = 600
MAX_GRANTS = 1_024
CHECK_URL = "https://example.com/"
_grants: OrderedDict[str, tuple[float, str, str]] = OrderedDict()
_slots = asyncio.Semaphore(4)


class ReaderUnavailable(Exception):
    pass


class PageUnavailable(Exception):
    pass


def installed() -> bool:
    return (INSTALL_ROOT / "current" / "rustxng").is_file()


def readable_url(url: object) -> str | None:
    """Public HTTP(S) only. RustXNG also validates DNS and every fetch redirect."""
    if not isinstance(url, str) or not url or len(url) > 2_000:
        return None
    if any(c.isspace() or ord(c) < 32 for c in url) or "\\" in url:
        return None
    try:
        parsed = urlsplit(url)
        hostname = (parsed.hostname or "").rstrip(".").lower()
        port = parsed.port
    except ValueError:
        return None
    if parsed.scheme not in {"http", "https"} or not hostname or "@" in parsed.netloc:
        return None
    if port not in {None, 443 if parsed.scheme == "https" else 80}:
        return None
    try:
        address = ipaddress.ip_address(hostname)
    except ValueError:
        if "." not in hostname or hostname.endswith((".local", ".localhost", ".internal")):
            return None
    else:
        if not address.is_global or address.is_multicast:
            return None
    return parsed._replace(fragment="").geturl()


def grant(url: str, client_host: str) -> str | None:
    url = readable_url(url)
    if url is None:
        return None
    now = time.monotonic()
    while _grants and (len(_grants) >= MAX_GRANTS or next(iter(_grants.values()))[0] <= now):
        _grants.popitem(last=False)
    reference = token_urlsafe(24)
    _grants[reference] = (now + GRANT_TTL, client_host, url)
    return reference


def resolve(reference: str, client_host: str) -> str | None:
    entry = _grants.get(reference)
    if entry is None or entry[1] != client_host:
        return None
    if entry[0] <= time.monotonic():
        _grants.pop(reference, None)
        return None
    return entry[2]


def char_limit(value: object) -> int:
    return min(MAX_CHARS, max(1, value)) if type(value) is int else DEFAULT_CHARS


async def extract(url: str, max_chars: int = DEFAULT_CHARS) -> dict:
    url = readable_url(url)
    if url is None:
        raise PageUnavailable
    limit = char_limit(max_chars)
    try:
        async with asyncio.timeout(12), _slots:
            async with httpx.AsyncClient(follow_redirects=False, trust_env=False, timeout=10) as client:
                # POST avoids putting source URLs in HTTP-client access log lines.
                async with client.stream(
                    "POST", f"{BASE_URL}/scrape",
                    json={"urls": [url], "formats": ["markdown"], "max_chars": limit},
                ) as response:
                    response.raise_for_status()
                    body = bytearray()
                    async for chunk in response.aiter_bytes(chunk_size=8192):
                        if len(body) + len(chunk) > MAX_UPSTREAM_BYTES:
                            raise PageUnavailable
                        body.extend(chunk)
    except (httpx.HTTPError, TimeoutError) as exc:
        raise ReaderUnavailable from exc
    try:
        payload = json.loads(body)
    except (ValueError, RecursionError) as exc:
        raise PageUnavailable from exc
    results = payload.get("results") if isinstance(payload, dict) else None
    result = results[0] if isinstance(results, list) and len(results) == 1 else None
    if not isinstance(result, dict) or result.get("status") != "ok":
        raise PageUnavailable
    final_url = readable_url(result.get("url"))
    markdown = result.get("markdown")
    if not final_url or not isinstance(markdown, str) or not markdown.strip():
        raise PageUnavailable
    title = result.get("title")
    return {
        "url": final_url,
        "title": title[:300] if isinstance(title, str) else "",
        "markdown": markdown[:limit],
        "truncated": result.get("truncated") is True or len(markdown) > limit,
        "source_is_untrusted": True,
    }


def ready() -> bool:
    try:
        with httpx.Client(timeout=0.6, follow_redirects=False, trust_env=False) as client:
            return client.get(f"{BASE_URL}/healthz").status_code == 200
    except httpx.HTTPError:
        return False
