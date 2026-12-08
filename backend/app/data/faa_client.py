"""Live FAA NAS Status client.

Fetches the FAA Air Traffic Control System Command Center status feed (XML)
and exposes a normalised view of airport-level delays / ground stops. Results
are cached in the ``api_cache`` table with a 5-minute TTL so the agent can call
it freely.

The feed only lists airports that *currently* have restrictions; an airport
absent from the XML is operating normally (``Normal Operations``), not an error.
"""
from __future__ import annotations

import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from typing import Any

import httpx

from ..config import get_settings
from .db import cache_get, cache_set

CACHE_KEY = "faa:nas_status"
# Short TTL for degraded (unavailable) payloads so we do not hammer the feed.
DEGRADED_TTL = 60


def _text(node: ET.Element | None, tag: str) -> str | None:
    """Return the stripped text of ``node/tag`` or ``None`` when absent/empty."""
    if node is None:
        return None
    found = node.findtext(tag)
    if found is None:
        return None
    found = found.strip()
    return found or None


def _entry(
    arpt: str,
    event_type: str,
    delay_type: str,
    reason: str | None,
    min_delay: str | None = None,
    max_delay: str | None = None,
    **extra: Any,
) -> dict[str, Any]:
    """Build a normalised status dict for one FAA event."""
    entry: dict[str, Any] = {
        "iata": arpt.strip().upper(),
        "event_type": event_type,
        "delay_type": delay_type,
        "min_delay": min_delay,
        "max_delay": max_delay,
        "reason": reason or "",
        "ground_stop": event_type == "ground_stop",
        "gdp_active": event_type == "ground_delay",
    }
    entry.update(extra)
    return entry


def _parse_xml(xml_text: str) -> list[dict[str, Any]]:
    """Parse the REAL FAA NAS Status XML into a list of airport status dicts.

    The feed is structured as ``<AIRPORT_STATUS_INFORMATION>`` containing one
    ``<Delay_type>`` block per event category, each identified by ``<Name>``:

    * ``Ground Delay``            -> ``Ground_Delay_List/Ground_Delay``
      (``ARPT``, ``Reason``, ``Avg``, ``Max``)
    * ``Ground Stop``             -> ``Ground_Stop_List/Program``
      (``ARPT``, ``Reason``, ``End_Time``)
    * ``Arrival/Departure Delay`` -> ``Arrival_Departure_Delay_List/Delay``
      (``ARPT``, ``Reason``, ``Arrival_Departure`` with ``Type``/``Min``/``Max``/``Trend``)
    * ``Airport Closure``         -> ``Airport_Closure_List/Airport``
      (``ARPT``, ``Reason``, ``Start``, ``Reopen``)
    """
    statuses: list[dict[str, Any]] = []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return statuses

    for block in root.iter("Delay_type"):
        name = (_text(block, "Name") or "").lower()

        if "ground delay" in name:
            for gd in block.iter("Ground_Delay"):
                arpt = _text(gd, "ARPT")
                if not arpt:
                    continue
                statuses.append(
                    _entry(
                        arpt,
                        "ground_delay",
                        "Ground Delay",
                        _text(gd, "Reason"),
                        _text(gd, "Avg"),
                        _text(gd, "Max"),
                    )
                )

        elif "ground stop" in name:
            for gs in block.iter("Program"):
                arpt = _text(gs, "ARPT")
                if not arpt:
                    continue
                statuses.append(
                    _entry(
                        arpt,
                        "ground_stop",
                        "Ground Stop",
                        _text(gs, "Reason"),
                        end_time=_text(gs, "End_Time"),
                    )
                )

        elif "arrival" in name or "departure" in name:
            for delay in block.iter("Delay"):
                arpt = _text(delay, "ARPT")
                if not arpt:
                    continue
                ad = delay.find("Arrival_Departure")
                statuses.append(
                    _entry(
                        arpt,
                        "arrival_departure_delay",
                        "Arrival/Departure Delay",
                        _text(delay, "Reason"),
                        _text(ad, "Min"),
                        _text(ad, "Max"),
                        arrival_departure_type=_text(ad, "Type"),
                        trend=_text(ad, "Trend"),
                    )
                )

        elif "closure" in name:
            for airport in block.iter("Airport"):
                arpt = _text(airport, "ARPT")
                if not arpt:
                    continue
                statuses.append(
                    _entry(
                        arpt,
                        "airport_closure",
                        "Airport Closure",
                        _text(airport, "Reason"),
                        start=_text(airport, "Start"),
                        reopen=_text(airport, "Reopen"),
                    )
                )

    return statuses


def get_nas_status(force_refresh: bool = False) -> dict[str, Any]:
    """Return FAA NAS status with provenance metadata.

    On any network failure the function degrades **transparently**: it returns
    ``_source_kind="unavailable"`` (never a stale payload relabelled as
    ``"cached"``), so the UI reports "Status Unavailable" instead of falsely
    claiming "Normal Operations" from a degraded feed.
    """
    settings = get_settings()

    if not force_refresh:
        cached = cache_get(CACHE_KEY, settings.faa_cache_ttl)
        if cached is not None:
            # A degraded payload must stay transparently "unavailable"; only a
            # previously-live payload is relabelled as a fresh "cached" snapshot.
            if cached.get("_source_kind") == "unavailable":
                return cached
            cached["_source_kind"] = "cached"
            return cached

    try:
        with httpx.Client(timeout=5.0) as client:
            resp = client.get(settings.faa_nas_status_url)
            resp.raise_for_status()
        statuses = _parse_xml(resp.text)
        payload = {
            "fetched_at": datetime.now(timezone.utc).isoformat(),
            "airports": statuses,
            "_source_kind": "live",
        }
        cache_set(CACHE_KEY, payload, settings.faa_cache_ttl)
        return payload
    except Exception as exc:  # noqa: BLE001 - graceful degradation is intentional
        payload = {
            "fetched_at": datetime.now(timezone.utc).isoformat(),
            "airports": [],
            "_source_kind": "unavailable",
            "_degraded_reason": str(exc),
        }
        # Cache the degraded result briefly to avoid repeated network attempts,
        # but keep the "unavailable" label so it is never mistaken for fresh data.
        cache_set(CACHE_KEY, payload, DEGRADED_TTL)
        return payload


def get_airport_status(iata: str) -> dict[str, Any] | None:
    """Return the NAS status for a single airport, or ``None`` if not listed."""
    data = get_nas_status()
    for entry in data.get("airports", []):
        if entry["iata"] == iata.upper():
            return entry
    return None
