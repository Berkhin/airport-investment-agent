"""Airport comparison engine - deterministic, no LLM.

Compares 2-5 airports side by side, surfaces the regulatory / infrastructure
flags that make an investment case non-obvious, and computes the congestion
delta between the fields. When any compared airport carries a noise/curfew cap
(e.g. SNA's John Wayne Settlement Agreement) the tool automatically adds an
assumption and a limitation warning: growth there is capped by municipal
agreement, not merely by terminal footprint.
"""
from __future__ import annotations

from ..data.db import fetch_airports, fetch_airports_by_basin, fetch_metrics_map
from .schemas import (
    AirportComparisonRow,
    CompareAirportsInput,
    CompareAirportsOutput,
    CongestionDelta,
    DataProvenance,
)
from .scoring import _live_status_map, compute_aiai

# Metrics compared for the congestion delta, with their display units.
_DELTA_METRICS = [
    ("delayed_departures_pct", "pp"),
    ("avg_delay_minutes", "min"),
]


def _regulatory_flags(record: dict) -> list[str]:
    flags: list[str] = []
    if record.get("noise_curfew_flag"):
        flags.append("noise_curfew")
    if record.get("slot_controlled_flag"):
        flags.append("slot_controlled")
    if record.get("runway_constraint_note"):
        flags.append("runway_constraint")
    return flags


def compare_airports(request: CompareAirportsInput) -> CompareAirportsOutput:
    """Compare airports and return a side-by-side matrix plus deltas.

    When ``request.weights`` is supplied the AIAI scores reuse the *same*
    normalised weights as ``rank_airports_by_region`` so a comparison run
    alongside a custom-weighted ranking never contradicts it (e.g. showing a
    baseline 58.42 below a re-weighted 59.7).
    """
    records = fetch_airports(request.airport_codes)
    metrics_map = fetch_metrics_map()
    codes = [r["iata"] for r in records]
    aiai_by_code = compute_aiai(codes, weights=request.weights)
    live_map, live_mode, live_as_of = _live_status_map()
    default_status = (
        "Status Unavailable" if live_mode == "unavailable" else "Normal Operations"
    )
    found_codes = {r["iata"] for r in records}
    unknown_codes = [c for c in request.airport_codes if c not in found_codes]

    rows: list[AirportComparisonRow] = []
    regulatory_flags: dict[str, list[str]] = {}
    for airport in records:
        metrics = metrics_map.get(airport["iata"], {})
        flags = _regulatory_flags(airport)
        regulatory_flags[airport["iata"]] = flags
        rows.append(
            AirportComparisonRow(
                iata=airport["iata"],
                name=airport["name"],
                delayed_departures_pct=metrics.get("delayed_departures_pct"),
                avg_delay_minutes=metrics.get("avg_delay_minutes"),
                gdp_events_annual=metrics.get("gdp_events_annual"),
                avg_load_factor_pct=metrics.get("avg_load_factor_pct"),
                live_faa_status=live_map.get(airport["iata"], default_status),
                aiai_score=aiai_by_code.get(airport["iata"], 0.0),
                noise_curfew_flag=int(airport.get("noise_curfew_flag") or 0),
                slot_controlled_flag=int(airport.get("slot_controlled_flag") or 0),
                runway_constraint_note=airport.get("runway_constraint_note"),
                regulatory_note=airport.get("regulatory_note"),
            )
        )

    # Congestion delta: max - min across the compared set, per metric.
    congestion_delta: list[CongestionDelta] = []
    for metric, unit in _DELTA_METRICS:
        pairs = [
            (r.iata, getattr(r, metric))
            for r in rows
            if getattr(r, metric) is not None
        ]
        if len(pairs) >= 2:
            higher = max(pairs, key=lambda p: p[1])
            lower = min(pairs, key=lambda p: p[1])
            congestion_delta.append(
                CongestionDelta(
                    metric=metric,
                    delta=round(higher[1] - lower[1], 2),
                    unit=unit,
                    higher_airport=higher[0],
                )
            )

    # Metro peers: sibling airports in the same basin(s) as the requested set.
    metro_peers: list[str] = []
    if request.include_metro_peers:
        requested = set(codes)
        basins = {a.get("metro_basin") for a in records if a.get("metro_basin")}
        for basin in basins:
            if not basin:
                continue
            for peer in fetch_airports_by_basin(str(basin)):
                if peer["iata"] not in requested and peer["iata"] not in metro_peers:
                    metro_peers.append(peer["iata"])
        metro_peers.sort()

    # Noise-curfew warning (SNA-style municipal growth cap).
    curfew_airports = [r.iata for r in rows if r.noise_curfew_flag == 1]
    assumptions = [
        "Airports sharing a metro basin compete for the same catchment area.",
        "AIAI scores reuse the national-normalised scoring engine.",
    ]
    limitations = [
        "Congestion delta is a simple max-minus-min spread, not a causal estimate.",
    ]
    if unknown_codes:
        limitations.append(
            "Unknown IATA code(s) not present in the seeded dataset and therefore "
            f"excluded from the comparison: {', '.join(unknown_codes)}."
        )
    if curfew_airports:
        names = ", ".join(curfew_airports)
        verb = "operates" if len(curfew_airports) == 1 else "operate"
        assumptions.append(
            f"{names} {verb} under a noise/curfew cap: passenger growth is limited by "
            "municipal agreement, not only by terminal or runway footprint."
        )
        limitations.append(
            f"Growth projections for {names} must respect the legal throughput cap; "
            "capacity headroom is not freely investable."
        )

    as_of = str(
        next(
            (m.get("as_of_date") for m in metrics_map.values() if m.get("as_of_date")),
            "unknown",
        )
    )
    provenance = [
        DataProvenance(
            source="US DOT/BTS T-100 & On-Time Performance (TTM)",
            mode="cached_snapshot",
            as_of_date=as_of,
            coverage_note="Annual snapshot seeded into SQLite.",
        ),
        DataProvenance(
            source="FAA NAS Status",
            mode=live_mode,  # type: ignore[arg-type]
            as_of_date=live_as_of,
            coverage_note="Live feed lists only airports with active restrictions.",
        ),
    ]

    return CompareAirportsOutput(
        provenance=provenance,
        assumptions=assumptions,
        limitations=limitations,
        confidence="high" if len(rows) >= 2 else "low",
        confidence_reason=f"Compared {len(rows)} airport(s) with BTS metrics.",
        comparison_matrix=rows,
        congestion_delta=congestion_delta,
        regulatory_flags=regulatory_flags,
        metro_peers=metro_peers,
    )
