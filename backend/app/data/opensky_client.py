"""OpenSky Network REST client.

Used to estimate live traffic density around an airport (a proxy for current
capacity pressure). The public API is rate-limited and occasionally
unavailable, so every call uses a hard 4-second timeout and degrades gracefully
to cached or empty data.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import httpx

from ..config import get_settings
from .db import cache_get, cache_set

# Hard timeout mandated by the contract: anonymous OpenSky requests are heavily
# rate-limited, so we never block the agent for more than 4 seconds.
OPENSKY_TIMEOUT_SECONDS = 4.0


def _bbox(lat: float, lon: float, radius_deg: float = 0.5) -> tuple[float, float, float, float]:
    """Return a (lamin, lomin, lamax, lomax) bounding box around a point."""
    return (lat - radius_deg, lon - radius_deg, lat + radius_deg, lon + radius_deg)


def get_traffic_density(iata: str, lat: float, lon: float) -> dict[str, Any]:
    """Return the number of aircraft currently within ~55 km of the airport.

    Result shape::

        {"iata": "SFO", "aircraft_count": 42, "_source_kind": "live"}
    """
    settings = get_settings()
    cache_key = f"opensky:traffic:{iata.upper()}"

    cached = cache_get(cache_key, settings.opensky_cache_ttl)
    if cached is not None:
        cached["_source_kind"] = "cached"
        return cached

    lamin, lomin, lamax, lomax = _bbox(lat, lon)
    params = {
        "lamin": lamin,
        "lomin": lomin,
        "lamax": lamax,
        "lomax": lomax,
    }
    auth = None
    if settings.opensky_username and settings.opensky_password:
        auth = (settings.opensky_username, settings.opensky_password)

    try:
        with httpx.Client(timeout=OPENSKY_TIMEOUT_SECONDS) as client:
            resp = client.get(
                f"{settings.opensky_base_url}/states/all",
                params=params,
                auth=auth,
            )
            resp.raise_for_status()
            body = resp.json()
        states = body.get("states") or []
        payload = {
            "iata": iata.upper(),
            "aircraft_count": len(states),
            "fetched_at": datetime.now(timezone.utc).isoformat(),
            "_source_kind": "live",
        }
        cache_set(cache_key, payload, settings.opensky_cache_ttl)
        return payload
    except Exception as exc:  # noqa: BLE001 - graceful degradation
        stale = cache_get(cache_key, ttl_seconds=10**9)
        if stale is not None:
            stale["_source_kind"] = "cached"
            stale["_degraded_reason"] = str(exc)
            return stale
        return {
            "iata": iata.upper(),
            "aircraft_count": None,
            "fetched_at": None,
            "_source_kind": "unavailable",
            "_degraded_reason": str(exc),
        }
