"""Unmet-demand proxy model - deterministic, no LLM.

No public dataset directly measures "unmet demand". This module builds a
transparent **Unmet Demand Pressure Index (0-100)** from four measurable proxy
signals:

1. **Seat Saturation** - load factor above the national median (demand being
   rationed by price or schedule).
2. **Fare Premium** - average domestic fare relative to the US average and to
   same-basin peers (a price premium signals supply short of willingness to pay).
3. **Operational Bottleneck** - GDP events + delayed departures + a runway
   constraint note (e.g. SFO's closely-spaced 28L/28R).
4. **Catchment Spillover** - share of metro-basin traffic absorbed by sibling
   airports (OAK / SJC for SFO).

The model is deliberately simple and fully explainable. Because it is a proxy,
``confidence`` is always ``"medium"`` and the limitation is stated explicitly.
"""
from __future__ import annotations

from statistics import median

from ..data.db import fetch_airports, fetch_airports_by_basin, fetch_metrics_map
from .schemas import (
    DataProvenance,
    ProxyFactor,
    UnmetDemandInput,
    UnmetDemandOutput,
)

# Spillover share at which the catchment proxy saturates.
SPILLOVER_SATURATION = 0.5


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def _norm(value: float | None, lo: float, hi: float) -> float:
    if value is None or hi <= lo:
        return 0.0
    return _clamp((value - lo) / (hi - lo))


def _benchmarks(metrics: list[dict]) -> dict[str, float]:
    load_factors = [m["avg_load_factor_pct"] for m in metrics if m.get("avg_load_factor_pct") is not None]
    fares = [m["avg_domestic_fare_usd"] for m in metrics if m.get("avg_domestic_fare_usd") is not None]
    delays = [m["delayed_departures_pct"] for m in metrics if m.get("delayed_departures_pct") is not None]
    gdps = [m["gdp_events_annual"] for m in metrics if m.get("gdp_events_annual") is not None]
    return {
        "median_load_factor_pct": round(median(load_factors), 2) if load_factors else 0.0,
        "avg_domestic_fare_usd": round(sum(fares) / len(fares), 2) if fares else 0.0,
        "avg_delayed_departures_pct": round(sum(delays) / len(delays), 2) if delays else 0.0,
        "avg_gdp_events_annual": round(sum(gdps) / len(gdps), 2) if gdps else 0.0,
        "max_load_factor_pct": round(max(load_factors), 2) if load_factors else 100.0,
        "max_fare_usd": round(max(fares), 2) if fares else 1.0,
        "max_gdp_events_annual": round(max(gdps), 2) if gdps else 1.0,
        "max_delayed_departures_pct": round(max(delays), 2) if delays else 1.0,
    }


def estimate_unmet_demand(request: UnmetDemandInput) -> UnmetDemandOutput:
    """Estimate unmet demand pressure and spillover for a primary airport."""
    records = fetch_airports([request.airport_code])
    metrics_map = fetch_metrics_map()
    benchmarks = _benchmarks(list(metrics_map.values()))

    if not records:
        return UnmetDemandOutput(
            provenance=[],
            assumptions=[],
            limitations=[
                f"Unknown IATA code '{request.airport_code}' is not present in the "
                "seeded database; no unmet-demand estimate could be produced."
            ],
            confidence="low",
            confidence_reason=f"Unknown airport: {request.airport_code}.",
            airport_code=request.airport_code,
            unmet_demand_pressure_index=0.0,
            bottleneck_type="mixed",
            factors=[],
            catchment_airports=[],
            us_benchmarks=benchmarks,
        )

    airport = records[0]
    metrics = metrics_map.get(airport["iata"], {})
    load_factor = metrics.get("avg_load_factor_pct")
    fare = metrics.get("avg_domestic_fare_usd")
    delayed = metrics.get("delayed_departures_pct")
    gdp = metrics.get("gdp_events_annual")
    enplanements = metrics.get("enplanements") or 0

    # --- Factor 1: Seat Saturation -------------------------------------
    median_lf = benchmarks["median_load_factor_pct"]
    max_lf = benchmarks["max_load_factor_pct"]
    saturation = _clamp(
        ((load_factor or 0.0) - median_lf) / (max_lf - median_lf) if max_lf > median_lf else 0.0
    )

    # --- Factor 2: Fare Premium ----------------------------------------
    avg_fare = benchmarks["avg_domestic_fare_usd"]
    max_fare = benchmarks["max_fare_usd"]
    fare_ratio = (fare / avg_fare) if (fare and avg_fare) else 1.0
    fare_premium = _clamp(
        (fare_ratio - 1.0) / ((max_fare / avg_fare) - 1.0)
        if (avg_fare and max_fare > avg_fare)
        else 0.0
    )

    # --- Factor 3: Operational Bottleneck ------------------------------
    gdp_norm = _norm(gdp, 0.0, benchmarks["max_gdp_events_annual"])
    delay_norm = _norm(delayed, 0.0, benchmarks["max_delayed_departures_pct"])
    runway_flag = 1.0 if airport.get("runway_constraint_note") else 0.0
    bottleneck = _clamp(0.4 * gdp_norm + 0.3 * delay_norm + 0.3 * runway_flag)

    # --- Factor 4: Catchment Spillover ---------------------------------
    # Spillover pressure is only meaningful when the subject airport commands a
    # fare premium over its basin peers: a *cheaper* airport is the recipient of
    # overflow, not its source. Scaling the raw peer share by the fare premium
    # fixes the previously inverted proxy (which scored small recipient airports
    # like OAK/MHT above the constrained hub SFO).
    catchment_airports: list[str] = []
    spillover_share = 0.0
    spillover = 0.0
    if request.include_catchment_airports and airport.get("metro_basin"):
        peers = [
            p
            for p in fetch_airports_by_basin(airport["metro_basin"])
            if p["iata"] != airport["iata"]
        ]
        peer_enplanements = sum(
            (metrics_map.get(p["iata"], {}).get("enplanements") or 0) for p in peers
        )
        total = enplanements + peer_enplanements
        spillover_share = (peer_enplanements / total) if total else 0.0
        catchment_airports = [p["iata"] for p in peers]

        peer_fares = [
            metrics_map.get(p["iata"], {}).get("avg_domestic_fare_usd") for p in peers
        ]
        peer_fares = [f for f in peer_fares if f]
        avg_peer_fare = sum(peer_fares) / len(peer_fares) if peer_fares else 0.0
        if avg_peer_fare > 0 and fare:
            fare_premium_ratio = _clamp((fare - avg_peer_fare) / avg_peer_fare, 0.0, 1.0)
        else:
            fare_premium_ratio = 0.0
        spillover = _clamp((spillover_share / SPILLOVER_SATURATION) * fare_premium_ratio)

    index = round((saturation + fare_premium + bottleneck + spillover) / 4.0 * 100.0, 2)

    # --- Bottleneck classification -------------------------------------
    if runway_flag and gdp_norm >= 0.5:
        bottleneck_type = "airspace_runway"
    elif airport.get("noise_curfew_flag"):
        bottleneck_type = "regulatory"
    elif saturation >= 0.5 and gdp_norm < 0.5:
        bottleneck_type = "terminal"
    else:
        bottleneck_type = "mixed"

    factors = [
        ProxyFactor(
            name="seat_saturation",
            value=round(load_factor or 0.0, 2),
            us_benchmark=median_lf,
            interpretation="Load factor above the national median implies rationed demand.",
        ),
        ProxyFactor(
            name="fare_premium",
            value=round(fare or 0.0, 2),
            us_benchmark=avg_fare,
            interpretation="Fare above the US average signals supply short of willingness to pay.",
        ),
        ProxyFactor(
            name="operational_bottleneck",
            value=round(gdp or 0.0, 2),
            us_benchmark=benchmarks["avg_gdp_events_annual"],
            interpretation="GDP events + delays + runway constraint indicate capacity stress.",
        ),
        ProxyFactor(
            name="catchment_spillover",
            value=round(spillover, 3),
            us_benchmark=SPILLOVER_SATURATION,
            interpretation=(
                "Basin overflow pressure, scaled by the airport's fare premium over "
                "its basin peers (a cheaper airport is the recipient, not the source)."
            ),
        ),
    ]

    provenance = [
        DataProvenance(
            source="US DOT/BTS T-100 & On-Time Performance (TTM)",
            mode="cached_snapshot",
            as_of_date=metrics.get("as_of_date", "unknown"),
            coverage_note="Annual snapshot seeded into SQLite.",
        ),
        DataProvenance(
            source="Unmet-demand proxy model",
            mode="hybrid",
            as_of_date=metrics.get("as_of_date", "unknown"),
            coverage_note="Derived from observable proxies; not a direct demand measurement.",
        ),
    ]
    assumptions = [
        "Unmet demand is proxied by four observable signals, equally weighted.",
        "Catchment spillover uses same-basin enplanement shares as a proxy for overflow.",
    ]
    limitations = [
        "A production-grade estimate requires paid O&D data (MIDT/Sabre) and booking-denial statistics.",
        "The proxy cannot separate suppressed demand from genuine preference shifts.",
    ]

    return UnmetDemandOutput(
        provenance=provenance,
        assumptions=assumptions,
        limitations=limitations,
        confidence="medium",
        confidence_reason=(
            "Proxy methodology: unmet demand is not directly observable in public APIs. "
            "A precise estimate needs paid O&D (MIDT/Sabre) and booking-denial data."
        ),
        airport_code=airport["iata"],
        unmet_demand_pressure_index=index,
        bottleneck_type=bottleneck_type,  # type: ignore[arg-type]
        factors=factors,
        catchment_airports=catchment_airports,
        us_benchmarks=benchmarks,
    )
