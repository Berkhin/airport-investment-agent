"""Live airport status tool - deterministic, no LLM.

Combines the FAA NAS Status feed (5-minute TTL cache) with an optional OpenSky
traffic-density probe (hard 4-second timeout, graceful fallback). Returns the
current delay / Ground Delay Program / Ground Stop state for each airport plus a
``fetched_at_utc`` timestamp.
"""
from __future__ import annotations

from datetime import datetime, timezone

from ..data import faa_client, opensky_client
from ..data.db import fetch_airports
from .schemas import (
    DataProvenance,
    LiveAirportStatus,
    LiveStatusInput,
    LiveStatusOutput,
)


def _status_from_entry(entry: dict | None, feed_available: bool = True) -> tuple[str, dict]:
    """Return ``(status_label, fields)`` for a NAS entry (or normal ops).

    When the FAA feed itself is unreachable (``feed_available=False``) an absent
    airport is reported as "Status Unavailable" rather than falsely claiming
    "Normal Operations".
    """
    if not entry:
        return ("Normal Operations" if feed_available else "Status Unavailable"), {
            "delay_type": None,
            "ground_stop": False,
            "gdp_active": False,
            "min_delay": None,
            "max_delay": None,
            "reason": None,
        }
    ground_stop = bool(entry.get("ground_stop"))
    delay_type = entry.get("delay_type")
    if ground_stop:
        label = "Ground Stop"
    elif delay_type and delay_type != "None":
        label = str(delay_type)
    else:
        label = "Normal Operations"
    return label, {
        "delay_type": delay_type,
        "ground_stop": ground_stop,
        "gdp_active": bool(delay_type and "GDP" in str(delay_type).upper()),
        "min_delay": entry.get("min_delay"),
        "max_delay": entry.get("max_delay"),
        "reason": entry.get("reason") or None,
    }


def get_live_airport_status(request: LiveStatusInput) -> LiveStatusOutput:
    """Return live FAA / OpenSky status for the requested airports."""
    nas = faa_client.get_nas_status()
    nas_kind = nas.get("_source_kind", "unavailable")
    if nas_kind == "live":
        nas_mode = "live"
    elif nas_kind == "unavailable":
        nas_mode = "unavailable"
    else:
        nas_mode = "cached_snapshot"
    feed_available = nas_kind != "unavailable"
    fetched_at = nas.get("fetched_at") or datetime.now(timezone.utc).isoformat()

    nas_by_iata = {entry["iata"]: entry for entry in nas.get("airports", [])}
    airport_records = {a["iata"]: a for a in fetch_airports(request.airport_codes)}

    statuses: list[LiveAirportStatus] = []
    opensky_used = False
    for code in request.airport_codes:
        label, fields = _status_from_entry(nas_by_iata.get(code), feed_available)

        aircraft_count = None
        record = airport_records.get(code)
        if record is not None:
            try:
                density = opensky_client.get_traffic_density(
                    code, record["lat"], record["lon"]
                )
                aircraft_count = density.get("aircraft_count")
                opensky_used = opensky_used or density.get("_source_kind") == "live"
            except Exception:  # noqa: BLE001 - OpenSky is best-effort
                aircraft_count = None

        statuses.append(
            LiveAirportStatus(
                iata=code,
                status=label,
                aircraft_count=aircraft_count,
                **fields,
            )
        )

    provenance = [
        DataProvenance(
            source="FAA NAS Status",
            mode=nas_mode,  # type: ignore[arg-type]
            as_of_date=fetched_at,
            coverage_note="Feed lists only airports with active restrictions; absence = normal ops.",
        ),
        DataProvenance(
            source="OpenSky Network",
            mode="live" if opensky_used else "cached_snapshot",
            as_of_date=fetched_at,
            coverage_note="Anonymous requests are rate-limited; 4s timeout with graceful fallback.",
        ),
    ]
    assumptions = [
        "An airport absent from the FAA feed is treated as operating normally.",
    ]
    limitations = [
        "OpenSky historical flights update once daily; live density is best-effort.",
    ]

    if nas_kind == "live":
        confidence = "high"
    elif nas_kind == "unavailable":
        confidence = "low"
    else:
        confidence = "medium"

    return LiveStatusOutput(
        provenance=provenance,
        assumptions=assumptions,
        limitations=limitations,
        confidence=confidence,  # type: ignore[arg-type]
        confidence_reason=(
            "Live FAA feed retrieved."
            if nas_kind == "live"
            else f"FAA feed degraded ({nas_kind}); status reported as unavailable."
        ),
        fetched_at_utc=fetched_at,
        statuses=statuses,
    )
