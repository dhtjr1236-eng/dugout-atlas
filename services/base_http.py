from __future__ import annotations

import asyncio
import json
import logging
import random
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import urljoin, urlsplit

import aiohttp
import requests

from config.settings import SETTINGS

LOGGER = logging.getLogger(__name__)
RETRYABLE = {408, 425, 429, 500, 502, 503, 504}
JSON_LIMIT = 20 * 1024 * 1024
BYTES_LIMIT = 5 * 1024 * 1024
TEXT_LIMIT = 100 * 1024 * 1024


REDIRECTS = {301, 302, 303, 307, 308}
MAX_REDIRECTS = 4
PROVIDERS = (
    {"statsapi.mlb.com", "baseballsavant.mlb.com", "www.mlb.com", "mlb.com",
     "img.mlbstatic.com", "www.mlbstatic.com"},
    {"www.fangraphs.com", "fangraphs.com"},
    {"www.baseball-reference.com", "baseball-reference.com"},
)


class HttpError(RuntimeError):
    def __init__(self, message: str, *, status: int | None = None, retry_after: float | None = None):
        super().__init__(message)
        self.status = status
        self.retry_after = retry_after


def _retry_after(value: str | None) -> float | None:
    if not value:
        return None
    try:
        return min(60.0, max(0.0, float(value)))
    except ValueError:
        try:
            return min(60.0, max(0.0, (parsedate_to_datetime(value) - datetime.now(timezone.utc)).total_seconds()))
        except (ValueError, TypeError, OverflowError):
            return None


def _delay(attempt: int, error: Exception) -> float:
    retry_after = getattr(error, "retry_after", None)
    return retry_after if retry_after is not None else min(2 ** (attempt - 1), 8) + random.uniform(0, 0.25)


def _should_retry(error: Exception) -> bool:
    return not isinstance(error, HttpError) or error.status in RETRYABLE


def _provider(url: str) -> set[str]:
    try:
        parts = urlsplit(url)
        if (parts.scheme == "https" and parts.port in (None, 443) and parts.username is None
                and parts.password is None and "\\" not in url and not any(c.isspace() for c in url)):
            for hosts in PROVIDERS:
                if parts.hostname in hosts:
                    return hosts
    except ValueError:
        pass
    raise HttpError("Invalid data provider URL")


def _check(status: int, headers, url: str, hops: int, limit: int) -> str | None:
    if status in REDIRECTS:
        location = headers.get("Location")
        if not location or hops >= MAX_REDIRECTS:
            raise HttpError("Missing or excessive provider redirect")
        try:
            target = urljoin(url, location)
        except ValueError as exc:
            raise HttpError("Invalid provider redirect") from exc
        if _provider(target) != _provider(url):
            raise HttpError("Provider changed during redirect")
        return target
    if not 200 <= status < 300:
        raise HttpError(f"HTTP {status}", status=status,
                        retry_after=_retry_after(headers.get("Retry-After")))
    length = headers.get("Content-Length")
    if length and length.isdecimal() and (len(length) > 20 or int(length) > limit):
        raise HttpError("Response exceeds size limit")
    return None


def _decode_json(raw: bytes) -> dict[str, Any]:
    payload = json.loads(raw)
    if not isinstance(payload, dict):
        raise ValueError("Expected JSON object")
    return payload


def _decode_text(raw: bytes, encoding: str | None) -> str:
    # requests assumes ISO-8859-1 for text/* without an explicit charset.
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        try:
            return raw.decode(encoding or "cp1252", errors="replace")
        except LookupError:
            return raw.decode("utf-8", errors="replace")


def _final_error(error: Exception | None) -> HttpError:
    if isinstance(error, HttpError):
        return error
    return HttpError(str(error or "Unknown HTTP error"))


async def _read_limited(response: aiohttp.ClientResponse, limit: int) -> bytes:
    chunks = bytearray()
    async for chunk in response.content.iter_chunked(64 * 1024):
        if len(chunks) + len(chunk) > limit:
            raise HttpError("Response exceeds size limit")
        chunks.extend(chunk)
    return bytes(chunks)


async def _async_get(url: str, *, params: dict[str, Any] | None, timeout: int | None,
                     retries: int | None, limit: int, json_result: bool) -> Any:
    timeout = timeout or SETTINGS.request_timeout_seconds
    retries = max(1, retries if retries is not None else SETTINGS.request_retries)
    _provider(url)
    headers = {"User-Agent": SETTINGS.user_agent}
    if json_result:
        headers["Accept"] = "application/json"
    client_timeout = aiohttp.ClientTimeout(total=timeout, connect=min(timeout, 10), sock_read=timeout)
    last_error: Exception | None = None
    # A single session is reused for all attempts and closed deterministically.
    async with aiohttp.ClientSession(timeout=client_timeout, headers=headers) as session:
        for attempt in range(1, retries + 1):
            try:
                current = url
                for hop in range(MAX_REDIRECTS + 1):
                    async with session.get(current, params=None if hop else params,
                                           allow_redirects=False) as response:
                        target = _check(response.status, response.headers, current, hop, limit)
                        if target is not None:
                            current = target
                            continue
                        raw = await _read_limited(response, limit)
                        return _decode_json(raw) if json_result else raw
            except (aiohttp.ClientError, asyncio.TimeoutError, HttpError, ValueError) as exc:
                last_error = exc
                LOGGER.warning("GET failed attempt %s/%s (%s)", attempt, retries, exc)
                if attempt >= retries or not _should_retry(exc):
                    break
                await asyncio.sleep(_delay(attempt, exc))
    raise _final_error(last_error)


async def async_get_json(url: str, *, params: dict[str, Any] | None = None,
                         timeout: int | None = None, retries: int | None = None) -> dict[str, Any]:
    return await _async_get(url, params=params, timeout=timeout, retries=retries,
                            limit=JSON_LIMIT, json_result=True)


async def async_get_bytes(url: str, *, timeout: int | None = None,
                          retries: int | None = None) -> bytes:
    return await _async_get(url, params=None, timeout=timeout, retries=retries,
                            limit=BYTES_LIMIT, json_result=False)


class _StreamSession(requests.Session):
    # requests otherwise prepares Response.next and consumes the redirect body
    # even with allow_redirects=False. Only the checked loop below follows hops.
    def resolve_redirects(self, *args, **kwargs):
        return iter(())


def _sync_get(url: str, *, params=None, timeout=None, retries=None, json_result=False,
              user_agent=None, retry_rate_limit=True, limit=TEXT_LIMIT):
    _provider(url)
    timeout = timeout or SETTINGS.request_timeout_seconds
    retries = max(1, retries if retries is not None else SETTINGS.request_retries)
    headers = {"User-Agent": user_agent or SETTINGS.user_agent}
    if json_result:
        headers["Accept"] = "application/json"
    last_error: Exception | None = None
    with _StreamSession() as session:
        for attempt in range(1, retries + 1):
            try:
                current = url
                for hop in range(MAX_REDIRECTS + 1):
                    with session.get(current, params=None if hop else params, headers=headers,
                                     timeout=(min(timeout, 10), timeout), stream=True,
                                     allow_redirects=False) as response:
                        target = _check(response.status_code, response.headers, current, hop, limit)
                        if target is not None:
                            current = target
                            continue
                        chunks = bytearray()
                        for chunk in response.iter_content(chunk_size=64 * 1024):
                            if len(chunks) + len(chunk) > limit:
                                raise HttpError("Response exceeds size limit")
                            chunks.extend(chunk)
                        payload = _decode_json(chunks) if json_result else _decode_text(chunks, response.encoding)
                        return payload, response.url or current
            except (requests.RequestException, HttpError, ValueError) as exc:
                last_error = exc
                LOGGER.warning("GET failed attempt %s/%s (%s)", attempt, retries, exc)
                if attempt >= retries or not _should_retry(exc):
                    break
                if not retry_rate_limit and getattr(exc, "status", None) == 429:
                    break
                time.sleep(_delay(attempt, exc))
    raise _final_error(last_error)


def sync_get_json(url: str, *, params: dict[str, Any] | None = None, user_agent: str | None = None,
                  retry_rate_limit: bool = True) -> dict[str, Any]:
    return _sync_get(url, params=params, json_result=True, user_agent=user_agent,
                     retry_rate_limit=retry_rate_limit, limit=JSON_LIMIT)[0]


def sync_get_text(url: str, *, params: dict[str, Any] | None = None,
                  timeout: int | None = None, retries: int | None = None) -> str:
    return _sync_get(url, params=params, timeout=timeout, retries=retries)[0]


def sync_get_page(url: str, *, timeout: int) -> tuple[str, str]:
    """Keep the final validated URL so localized names retain their provenance."""
    return _sync_get(url, timeout=timeout, retries=1, limit=BYTES_LIMIT)
