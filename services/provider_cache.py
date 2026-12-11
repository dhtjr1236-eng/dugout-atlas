"""Process-local request sharing, freshness and source refresh boundaries."""
from __future__ import annotations

import asyncio
from collections import OrderedDict
from concurrent.futures import Future
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import wraps
from threading import RLock
from time import monotonic as clock

SOURCES = ("MLB", "FanGraphs", "Baseball-Reference", "Savant")
_epochs = dict.fromkeys(SOURCES, 0)
_lock = RLock()
_active = ContextVar("provider_generation", default=None)


def stamp(source):
    with _lock:
        return _epochs[source]


def snapshot():
    with _lock:
        return tuple(_epochs.values())


@contextmanager
def refresh(source=None):
    """Serialize invalidation with publication, never with a network call."""
    with _lock:
        for name in (SOURCES if source is None else (source,)):
            _epochs[name] += 1
        yield


@contextmanager
def publishing():
    with _lock:
        active = _active.get()
        yield active is None or all(_epochs[name] == version for name, version in active.items())


def guarded_write(fn):
    @wraps(fn)
    def write(*args, **kwargs):
        with publishing() as current:
            if current:
                return fn(*args, **kwargs)
    return write


def sourced(*sources):
    """Carry the generation observed at entry through nested synchronous calls."""
    def decorate(fn):
        @wraps(fn)
        def load(*args, **kwargs):
            with _lock:
                version = {s: _epochs[s] for s in sources}
                token = _active.set({**version, **(_active.get() or {})})
            try:
                return fn(*args, **kwargs)
            finally:
                _active.reset(token)
        return load
    return decorate


@dataclass(frozen=True)
class Entry:
    value: object
    as_of: str | None
    until: float
    failures: int = 0
    error: Exception | None = None

    @property
    def status(self):
        if self.error is not None:
            return "stale" if self.as_of else "failed"
        return "ok"


def key(url, params):
    return url, tuple(sorted((name, str(value)) for name, value in params.items()))


def ready(owner, source, identity):
    with _lock:
        epoch = (_active.get() or {}).get(source, _epochs[source])
        entry = getattr(owner, "_provider_entries", {}).get((source, epoch, identity))
        return entry is not None and entry.until > clock()


def request(owner, source, identity, ttl, fetch, *, stale=False, limit=48):
    """Coalesce equal requests. The next lookup retries a first transient failure."""
    with _lock:
        epoch = (_active.get() or {}).get(source, _epochs[source])
        cache_key = source, epoch, identity
        cache = vars(owner).setdefault("_provider_entries", OrderedDict())
        flights = vars(owner).setdefault("_provider_inflight", {})
        previous = cache.get(cache_key)
        if previous and previous.until > clock():
            cache.move_to_end(cache_key)
            return _result(previous, stale)
        pending = flights.get(cache_key)
        leader = pending is None
        if leader:
            pending = flights[cache_key] = Future()
    if not leader:
        return _result(pending.result(), stale)
    try:
        try:
            value = fetch()
            entry = Entry(value, datetime.now(UTC).isoformat(timespec="seconds"), clock() + ttl)
        except Exception as exc:
            failures = (previous.failures if previous else 0) + 1
            delay = 0 if failures == 1 else min(30, 2 ** min(failures - 2, 5))
            if getattr(exc, "status", None) == 429:
                delay = min(60, max(delay, getattr(exc, "retry_after", None) or 1))
            entry = Entry(previous.value if previous else None, previous.as_of if previous else None,
                          clock() + delay, failures, exc.with_traceback(None))
        with _lock:
            if _epochs[source] == epoch and (ttl > 0 or entry.error is not None):
                cache[cache_key] = entry
                cache.move_to_end(cache_key)
                while len(cache) > limit:
                    cache.popitem(last=False)
            elif ttl == 0:
                cache.pop(cache_key, None)
            pending.set_result(entry)
    except BaseException as exc:
        pending.set_exception(exc)
        raise
    finally:
        with _lock:
            flights.pop(cache_key, None)
    return _result(entry, stale)


def _result(entry, stale):
    if stale:
        return entry
    if entry.error is not None:
        raise entry.error
    return entry.value


async def shared_async(owner, source, identity, fetch):
    """Share a pending async call even across the separate loops of Qt workers."""
    with _lock:
        token = source, _epochs[source], identity
        flights = vars(owner).setdefault("_async_requests", {})
        pending = flights.get(token)
        if pending is None:
            pending = flights[token] = Future()
            leader = True
        else:
            leader = False
    if not leader:
        return await asyncio.shield(asyncio.wrap_future(pending))
    try:
        value = await fetch()
        pending.set_result(value)
        return value
    except BaseException as exc:
        pending.set_exception(exc)
        raise
    finally:
        with _lock:
            flights.pop(token, None)
