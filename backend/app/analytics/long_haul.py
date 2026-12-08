"""Long-haul route analysis - deterministic, no LLM.

Aggregates T-100 ``route_segments`` for an origin and splits them into
**Passenger** (``service_class`` F/L) and **All-Cargo** (G/P) buckets. A freighter
route (e.g. ANC -> Asia) is economically meaningful even when no passenger
service exists, so the two segments are reported independently.

When cargo accounts for more than 30% of long-haul departures the tool raises
``cargo_distortion_warning`` so the LLM separates a cargo hub from an investment
in passenger terminal capacity.
"""
from __future__ import annotations

from ..data.db import fetch_route_segments
from .schemas import (
    DataProvenance,
    LongHaulDestination,
    LongHaulShareInput,
    LongHaulShareOutput,
    TrafficBucket,
)

PASSENGER_CLASSES = {"F", "L"}
CARGO_CLASSES = {"G", "P"}
CARGO_DISTORTION_THRESHOLD = 0.30


def _bucket(scope: str, segments: list[dict], threshold: int) -> TrafficBucket:
    total_departures = sum(s["departures_performed"] for s in segments)
    long_haul = [s for s in segments if s["distance_miles"] >= threshold]
    long_haul_departures = sum(s["departures_performed"] for s in long_haul)

    total_seats = sum(s["seats"] for s in segments)
    long_haul_seats = sum(s["seats"] for s in long_haul)

    return TrafficBucket(
        scope=scope,  # type: ignore[arg-type]
        total_departures=total_departures,
        long_haul_departures=long_haul_departures,
        long_haul_departures_pct=(
            round(long_haul_departures / total_departures * 100.0, 2)
            if total_departures
            else 0.0
        ),
        long_haul_seats_pct=(
            round(long_haul_seats / total_seats * 100.0, 2) if total_seats else None
        ),
    )


def _top_destinations(segments: list[dict], threshold: int, limit: int = 5) -> list[LongHaulDestination]:
    """Top long-haul destinations, grouped by ``(dest_iata, service_class)``.

    Grouping by destination *and* service class ensures passenger (F/L) and
    all-cargo (G/P) departures to the same destination (e.g. ANC -> NRT) are
    never merged into a single misleading row.
    """
    long_haul = [s for s in segments if s["distance_miles"] >= threshold]
    by_key: dict[tuple[str, str], dict] = {}
    for seg in long_haul:
        key = (seg["dest_iata"], seg["service_class"])
        entry = by_key.setdefault(
            key,
            {
                "dest_iata": seg["dest_iata"],
                "dest_country": seg["dest_country"],
                "distance_miles": seg["distance_miles"],
                "service_class": seg["service_class"],
                "departures_performed": 0,
            },
        )
        entry["departures_performed"] += seg["departures_performed"]
        if seg["distance_miles"] > entry["distance_miles"]:
            entry["distance_miles"] = seg["distance_miles"]
    ordered = sorted(by_key.values(), key=lambda e: e["departures_performed"], reverse=True)
    return [LongHaulDestination(**entry) for entry in ordered[:limit]]


def analyze_long_haul_share(request: LongHaulShareInput) -> LongHaulShareOutput:
    """Split an airport's long-haul traffic into passenger vs all-cargo."""
    segments = fetch_route_segments(request.airport_code)
    threshold = request.distance_threshold_miles

    passenger_segments = [s for s in segments if s["service_class"] in PASSENGER_CLASSES]
    cargo_segments = [s for s in segments if s["service_class"] in CARGO_CLASSES]

    if request.traffic_scope == "passenger_only":
        passenger_bucket = _bucket("passenger", passenger_segments, threshold)
        cargo_bucket = _bucket("all_cargo", [], threshold)
        top_segments = passenger_segments
    elif request.traffic_scope == "all_flights":
        passenger_bucket = _bucket("passenger", segments, threshold)
        cargo_bucket = _bucket("all_cargo", [], threshold)
        top_segments = segments
    else:  # "split"
        passenger_bucket = _bucket("passenger", passenger_segments, threshold)
        cargo_bucket = _bucket("all_cargo", cargo_segments, threshold)
        top_segments = segments

    total_long_haul = passenger_bucket.long_haul_departures + cargo_bucket.long_haul_departures
    total_departures = passenger_bucket.total_departures + cargo_bucket.total_departures
    overall_long_haul_pct = (
        round(total_long_haul / total_departures * 100.0, 2) if total_departures else 0.0
    )

    cargo_share = (
        cargo_bucket.long_haul_departures / total_long_haul if total_long_haul else 0.0
    )
    cargo_distortion_warning = cargo_share > CARGO_DISTORTION_THRESHOLD

    period = segments[0]["period"] if segments else "unknown"
    provenance = [
        DataProvenance(
            source="US DOT/BTS T-100 Segment",
            mode="cached_snapshot",
            as_of_date=period,
            coverage_note="Segment rows seeded into SQLite; refresh via BTS SODA client.",
        )
    ]
    assumptions = [
        f"Long-haul threshold set to {threshold} miles (industry widebody range).",
        "Passenger = service_class F/L; All-Cargo = service_class G/P.",
    ]
    limitations = [
        "Distances are T-100 reported segment miles, not great-circle estimates.",
        "Cargo seats are not meaningful, so long_haul_seats_pct is passenger-only.",
    ]
    if cargo_distortion_warning:
        assumptions.append(
            f"Cargo accounts for {cargo_share * 100:.0f}% of long-haul departures: "
            "the airport is a cargo hub, not a passenger long-haul gateway."
        )

    return LongHaulShareOutput(
        provenance=provenance,
        assumptions=assumptions,
        limitations=limitations,
        confidence="high" if segments else "low",
        confidence_reason=(
            f"Aggregated {len(segments)} T-100 segment row(s) for {request.airport_code}."
            if segments
            else f"No route segments found for {request.airport_code}."
        ),
        airport_code=request.airport_code,
        distance_threshold_miles=threshold,
        traffic_scope=request.traffic_scope,
        passenger=passenger_bucket,
        all_cargo=cargo_bucket,
        long_haul_departures_pct=overall_long_haul_pct,
        long_haul_seats_pct=passenger_bucket.long_haul_seats_pct,
        top_long_haul_destinations=_top_destinations(top_segments, threshold),
        cargo_distortion_warning=cargo_distortion_warning,
    )
