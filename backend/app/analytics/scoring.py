"""AIAI scoring engine - deterministic, no LLM.

The Airport Investment Attractiveness Index (AIAI) is a 0-100 score computed as
a weighted sum of four nationally-normalised sub-indices:

    demand          - annual enplanements (throughput scale)
    congestion      - delayed departures + FAA Ground Delay Program frequency
    yield_potential - average domestic fare + load factor
    headroom        - physical capacity (runways + gates) available for growth

Each sub-index is min-max normalised against the *national* seeded population so
that a regional query (e.g. New England) is scored in a national context rather
than artificially stretched from 0 to 100. Weights are auto-normalised to 1.0.
"""
from __future__ import annotations

from typing import Any, Literal

from ..data.db import (
    fetch_airports,
    fetch_airports_by_region,
    fetch_metrics_map,
)
from .schemas import (
    DataProvenance,
    RankAirportsInput,
    RankAirportsOutput,
    RankedAirport,
    ScoringWeights,
)

SUBINDEX_LABELS = {
    "demand": "Demand scale",
    "congestion": "Congestion pressure",
    "yield_potential": "Yield potential",
    "headroom": "Capacity headroom",
}

# Fields used to judge data completeness for the confidence verdict.
_CONFIDENCE_FIELDS = [
    "enplanements",
    "delayed_departures_pct",
    "gdp_events_annual",
    "avg_domestic_fare_usd",
    "avg_load_factor_pct",
]


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def _norm(value: float | None, lo: float, hi: float) -> float:
    if value is None:
        return 0.0
    if hi <= lo:
        return 0.5
    return _clamp((value - lo) / (hi - lo))


def _combined(airport: dict[str, Any], metrics_map: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Merge an airport row with its annual metrics row."""
    record = dict(airport)
    metrics = metrics_map.get(airport["iata"], {})
    for key, value in metrics.items():
        if key != "iata":
            record[key] = value
    return record


def _national_stats() -> dict[str, tuple[float, float]]:
    """Min/max of each normalisation field across the national population."""
    metrics = list(fetch_metrics_map().values())
    airports = fetch_airports()
    metrics_by_iata = {m["iata"]: m for m in metrics}

    def _bounds(values: list[Any]) -> tuple[float, float]:
        clean = [float(v) for v in values if v is not None]
        if not clean:
            return (0.0, 1.0)
        return (min(clean), max(clean))

    # Gate utilisation = enplanements per gate (a saturation proxy).
    gate_utilisation: list[float] = []
    for airport in airports:
        gates = airport.get("gate_count")
        enplanements = (metrics_by_iata.get(airport["iata"]) or {}).get("enplanements")
        if gates and enplanements:
            gate_utilisation.append(float(enplanements) / float(gates))

    return {
        "enplanements": _bounds([m.get("enplanements") for m in metrics]),
        "enplanements_yoy_pct": _bounds([m.get("enplanements_yoy_pct") for m in metrics]),
        "delayed_departures_pct": _bounds([m.get("delayed_departures_pct") for m in metrics]),
        "gdp_events_annual": _bounds([m.get("gdp_events_annual") for m in metrics]),
        "avg_domestic_fare_usd": _bounds([m.get("avg_domestic_fare_usd") for m in metrics]),
        "avg_load_factor_pct": _bounds([m.get("avg_load_factor_pct") for m in metrics]),
        "runway_count": _bounds([a.get("runway_count") for a in airports]),
        "gate_count": _bounds([a.get("gate_count") for a in airports]),
        "gate_utilisation": _bounds(gate_utilisation),
    }


def _sub_indices(
    record: dict[str, Any], stats: dict[str, tuple[float, float]]
) -> dict[str, float]:
    """Return the four sub-indices as 0-1 values.

    * ``demand`` blends throughput scale with year-over-year growth so it is
      genuinely distinct from raw enplanements.
    * ``headroom`` measures *investable* expansion room: it combines gate
      utilisation pressure (lower saturation = more physical room) with raw
      runway/gate scale, then applies a deterministic regulatory penalty so a
      noise/curfew cap (SNA) or slot control (JFK/LGA/DCA) genuinely lowers the
      investable headroom rather than only changing a text label.
    """
    demand = 0.60 * _norm(
        record.get("enplanements"), *stats["enplanements"]
    ) + 0.40 * _norm(record.get("enplanements_yoy_pct"), *stats["enplanements_yoy_pct"])
    congestion = 0.5 * _norm(
        record.get("delayed_departures_pct"), *stats["delayed_departures_pct"]
    ) + 0.5 * _norm(record.get("gdp_events_annual"), *stats["gdp_events_annual"])
    yield_potential = 0.5 * _norm(
        record.get("avg_domestic_fare_usd"), *stats["avg_domestic_fare_usd"]
    ) + 0.5 * _norm(record.get("avg_load_factor_pct"), *stats["avg_load_factor_pct"])

    gate_count = record.get("gate_count")
    enplanements = record.get("enplanements")
    if gate_count and enplanements:
        gate_util = float(enplanements) / float(gate_count)
        room = 1.0 - _norm(gate_util, *stats["gate_utilisation"])
    else:
        room = 0.0
    physical = 0.5 * _norm(
        record.get("runway_count"), *stats["runway_count"]
    ) + 0.5 * _norm(record.get("gate_count"), *stats["gate_count"])
    headroom = 0.5 * room + 0.5 * physical
    # Regulatory caps reduce *investable* headroom deterministically.
    if record.get("noise_curfew_flag"):
        headroom *= 0.25
    elif record.get("slot_controlled_flag"):
        headroom *= 0.50

    return {
        "demand": _clamp(demand),
        "congestion": _clamp(congestion),
        "yield_potential": _clamp(yield_potential),
        "headroom": _clamp(headroom),
    }


def normalise_weights(weights: ScoringWeights | None) -> ScoringWeights:
    """Return weights re-normalised so they sum to 1.0."""
    w = weights or ScoringWeights()
    total = w.demand + w.congestion + w.yield_potential + w.headroom
    if total <= 0:
        return ScoringWeights(demand=0.25, congestion=0.25, yield_potential=0.25, headroom=0.25)
    return ScoringWeights(
        demand=w.demand / total,
        congestion=w.congestion / total,
        yield_potential=w.yield_potential / total,
        headroom=w.headroom / total,
    )


def _aiai(sub: dict[str, float], weights: ScoringWeights) -> float:
    score = (
        sub["demand"] * weights.demand
        + sub["congestion"] * weights.congestion
        + sub["yield_potential"] * weights.yield_potential
        + sub["headroom"] * weights.headroom
    )
    return round(_clamp(score) * 100.0, 2)


def _confidence(record: dict[str, Any]) -> tuple[Literal["high", "medium", "low"], str]:
    present = sum(1 for f in _CONFIDENCE_FIELDS if record.get(f) is not None)
    ratio = present / len(_CONFIDENCE_FIELDS)
    if ratio >= 0.8:
        return "high", f"{present}/{len(_CONFIDENCE_FIELDS)} core metrics present."
    if ratio >= 0.5:
        return "medium", f"Only {present}/{len(_CONFIDENCE_FIELDS)} core metrics present."
    return "low", f"Sparse data: {present}/{len(_CONFIDENCE_FIELDS)} core metrics present."


def _live_status_map() -> tuple[dict[str, str], str, str]:
    """Return ``({iata: status}, mode, as_of)`` from the FAA NAS feed."""
    from ..data.faa_client import get_nas_status

    data = get_nas_status()
    kind = data.get("_source_kind", "unavailable")
    if kind == "live":
        mode = "live"
    elif kind == "unavailable":
        mode = "unavailable"
    else:
        mode = "cached_snapshot"
    as_of = data.get("fetched_at") or "unknown"
    statuses: dict[str, str] = {}
    for entry in data.get("airports", []):
        if entry.get("ground_stop"):
            statuses[entry["iata"]] = "Ground Stop"
        elif entry.get("delay_type") and entry["delay_type"] != "None":
            statuses[entry["iata"]] = str(entry["delay_type"])
        else:
            statuses[entry["iata"]] = "Normal Operations"
    return statuses, mode, as_of


def compute_aiai(
    codes: list[str], weights: ScoringWeights | None = None
) -> dict[str, float]:
    """Return ``{iata: aiai_score}`` using national normalisation."""
    records = fetch_airports(codes)
    metrics_map = fetch_metrics_map()
    stats = _national_stats()
    norm_weights = normalise_weights(weights)
    result: dict[str, float] = {}
    for airport in records:
        record = _combined(airport, metrics_map)
        result[airport["iata"]] = _aiai(_sub_indices(record, stats), norm_weights)
    return result


def rank_airports_by_region(request: RankAirportsInput) -> RankAirportsOutput:
    """Rank commercial airports in a region / set of states by AIAI."""
    weights = normalise_weights(request.weights)
    metrics_map = fetch_metrics_map()
    stats = _national_stats()

    region_airports = fetch_airports_by_region(request.region_or_states)
    live_map, live_mode, live_as_of = _live_status_map()
    default_status = (
        "Status Unavailable" if live_mode == "unavailable" else "Normal Operations"
    )

    ranked: list[RankedAirport] = []
    for airport in region_airports:
        record = _combined(airport, metrics_map)
        enplanements = record.get("enplanements")
        if enplanements is None or enplanements < request.min_enplanements:
            continue

        sub = _sub_indices(record, stats)
        contributions = {
            "demand": sub["demand"] * weights.demand,
            "congestion": sub["congestion"] * weights.congestion,
            "yield_potential": sub["yield_potential"] * weights.yield_potential,
            "headroom": sub["headroom"] * weights.headroom,
        }
        catalyst_key = max(contributions, key=lambda k: contributions[k])
        weakest_key = min(contributions, key=lambda k: contributions[k])

        if record.get("noise_curfew_flag"):
            risk = "Regulatory noise/curfew cap constrains growth"
        elif record.get("slot_controlled_flag"):
            risk = "Slot control limits new-entrant capacity"
        else:
            risk = f"{SUBINDEX_LABELS[weakest_key]} is the weakest factor"

        confidence, _ = _confidence(record)
        ranked.append(
            RankedAirport(
                iata=airport["iata"],
                name=airport["name"],
                state=airport["state"],
                region=airport["region"],
                hub_size=airport["hub_size"],
                enplanements=enplanements,
                aiai_score=_aiai(sub, weights),
                demand_index=round(sub["demand"] * 100.0, 2),
                congestion_index=round(sub["congestion"] * 100.0, 2),
                yield_potential_index=round(sub["yield_potential"] * 100.0, 2),
                headroom_index=round(sub["headroom"] * 100.0, 2),
                primary_catalyst=f"{SUBINDEX_LABELS[catalyst_key]} is the strongest driver",
                primary_risk=risk,
                live_faa_status=live_map.get(airport["iata"], default_status),
                confidence=confidence,
            )
        )

    ranked.sort(key=lambda r: r.aiai_score, reverse=True)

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
            coverage_note="Annual snapshot seeded into SQLite; refresh via BTS SODA client.",
        ),
        DataProvenance(
            source="FAA NAS Status",
            mode=live_mode,  # type: ignore[arg-type]
            as_of_date=live_as_of,
            coverage_note="Live feed lists only airports with active restrictions.",
        ),
    ]
    assumptions = [
        "AIAI sub-indices are min-max normalised against the national seeded population.",
        "Weights are auto-normalised to sum to 1.0 before scoring.",
    ]
    limitations = [
        "AIAI is a relative index, not an absolute valuation.",
        "Congestion uses delayed-departure share and GDP frequency as proxies for capacity stress.",
    ]

    return RankAirportsOutput(
        provenance=provenance,
        assumptions=assumptions,
        limitations=limitations,
        confidence="high" if ranked else "low",
        confidence_reason=(
            f"Scored {len(ranked)} airport(s) with complete BTS metrics."
            if ranked
            else "No airports matched the region / enplanement filter."
        ),
        region_or_states=request.region_or_states,
        min_enplanements=request.min_enplanements,
        weights=weights,
        ranked_airports=ranked,
    )
