"""BTS SODA API client (T-100 segment data & average fares).

The Bureau of Transportation Statistics publishes bulk datasets through the
Socrata (SODA) API. This client is used to *refresh* the local cache with
authoritative historical figures; the analytics layer always reads from the
local SQLite cache so it never blocks on the network.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import httpx

from ..config import get_settings
from .db import cache_get, cache_set

# Socrata dataset identifiers (public).
T100_DATASET = "626r-ns7y"      # Air Carrier Statistics (T-100 Segment)
FARES_DATASET = "3f4d-j2vz"     # Airline Origin and Destination Survey (DB1B)


def _soda_query(dataset: str, where: str, limit: int = 100) -> list[dict[str, Any]]:
    settings = get_settings()
    url = f"{settings.bts_soda_base_url}/{dataset}.json"
    params = {"$where": where, "$limit": limit}
    with httpx.Client(timeout=30.0) as client:
        resp = client.get(url, params=params)
        resp.raise_for_status()
        return resp.json()


def refresh_t100(iata: str) -> dict[str, Any]:
    """Refresh T-100 segment statistics for an airport into the cache."""
    settings = get_settings()
    cache_key = f"bts:t100:{iata.upper()}"
    try:
        rows = _soda_query(
            T100_DATASET,
            where=f"origin='{iata.upper()}'",
            limit=500,
        )
        payload = {
            "iata": iata.upper(),
            "rows": rows,
            "fetched_at": datetime.now(timezone.utc).isoformat(),
            "_source_kind": "live",
        }
        cache_set(cache_key, payload)
        return payload
    except Exception as exc:  # noqa: BLE001 - graceful degradation
        stale = cache_get(cache_key, ttl_seconds=10**9)
        if stale is not None:
            stale["_source_kind"] = "cached"
            stale["_degraded_reason"] = str(exc)
            return stale
        return {
            "iata": iata.upper(),
            "rows": [],
            "_source_kind": "unavailable",
            "_degraded_reason": str(exc),
        }


def get_cached_t100(iata: str) -> dict[str, Any] | None:
    """Return cached T-100 data if present and fresh (24h TTL)."""
    settings = get_settings()
    return cache_get(f"bts:t100:{iata.upper()}", settings.bts_cache_ttl)
