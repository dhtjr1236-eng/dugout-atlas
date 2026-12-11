"""League populations and their per-metric provenance."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context

import pandas as pd

from services import provider_cache
from services.freshness import source_ttl_days
from services.stat_rules import finite, points, scoped, series

_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="league")
SPRINT = {"Sprint Speed": ("sprint_speed", "sprint speed", "sprint_speed_ft_sec",
                           "sprint speed (ft / sec)", "sprint_speed_(ft_/_sec)", "sprint_speed_value")}


class Population(dict):
    def __init__(self):
        super().__init__()
        self.metadata = {}


def distributions(feeds):
    """Schedule only cold feeds. Merge the results in the requested display order."""
    def resolve(args):
        result = Population()
        load_feed(result, *args)
        return result

    pending = []
    for args in feeds:
        owner, source, url, params, _, columns, *_ = args
        if provider_cache.ready(owner, source, ("distribution", provider_cache.key(url, params), tuple(columns))):
            pending.append((args, None))
        else:
            pending.append((args, _pool.submit(copy_context().run, resolve, args)))
    combined = Population()
    for args, job in pending:
        result = job.result() if job else resolve(args)
        combined.update(result)
        combined.metadata.update(result.metadata)
    return combined


def load_feed(out, owner, source, url, params, season, columns, fetch, pitcher=False):
    request_key = provider_cache.key(url, params)

    def collect():
        frame = fetch()
        if not isinstance(frame, pd.DataFrame):
            raise ValueError("Expected a leaderboard")
        if not frame.empty:
            names = {str(c).strip().casefold() for c in frame}
            if not any(alias.casefold() in names for aliases in columns.values() for alias in aliases):
                raise ValueError("No recognized metric columns")
        frame = scoped(frame, season, pitcher)
        return {metric: series(frame, aliases, _rate if metric in {"K%", "BB%"} else finite)
                for metric, aliases in columns.items()}

    ttl = source_ttl_days(season, savant=source == "Savant") * 86400
    if source == "FanGraphs":
        ttl = min(ttl, 300)
    result = provider_cache.request(owner, source, ("distribution", request_key, tuple(columns)),
                                    ttl, collect, stale=True)
    for metric in columns:
        values = list((result.value or {}).get(metric, []))
        state = "empty" if result.status == "ok" and not values else result.status
        out[metric] = values
        out.metadata[metric] = dict(source=source, season=season, status=state, as_of=result.as_of,
                                    population=len(values), filters=dict(params))


def _rate(value):
    return points(value, unit="fraction")
