"""Q3 - ANC long-haul analysis with passenger vs all-cargo split.

Scenario: Anchorage (ANC) is a major cargo hub. The analysis must separate
passenger (F/L) from all-cargo (G/P) long-haul traffic and raise the
cargo-distortion warning, because freighters route through ANC even where
passenger demand is thin.
"""
from __future__ import annotations

from app.analytics.long_haul import analyze_long_haul_share
from app.analytics.schemas import LongHaulShareInput


def test_anc_splits_passenger_and_cargo():
    result = analyze_long_haul_share(LongHaulShareInput(airport_code="ANC"))

    assert result.passenger.total_departures > 0
    assert result.all_cargo.total_departures > 0
    assert result.passenger.long_haul_departures >= 1
    assert result.all_cargo.long_haul_departures >= 1


def test_cargo_distortion_warning_triggers():
    result = analyze_long_haul_share(LongHaulShareInput(airport_code="ANC"))
    assert result.cargo_distortion_warning is True


def test_long_haul_shares_are_bounded():
    result = analyze_long_haul_share(LongHaulShareInput(airport_code="ANC"))
    assert 0.0 <= result.long_haul_departures_pct <= 100.0
    assert result.long_haul_seats_pct is not None
    assert 0.0 <= result.long_haul_seats_pct <= 100.0
    # Cargo seats are not meaningful, so the cargo bucket reports None.
    assert result.all_cargo.long_haul_seats_pct is None


def test_top_long_haul_destinations():
    result = analyze_long_haul_share(LongHaulShareInput(airport_code="ANC"))
    dests = [d.dest_iata for d in result.top_long_haul_destinations]
    assert len(dests) == 5
    assert {"HKG", "ICN", "NRT", "PVG", "TPE"}.issubset(set(dests))
    for dest in result.top_long_haul_destinations:
        assert dest.distance_miles >= 3000


def test_passenger_only_scope_excludes_cargo():
    result = analyze_long_haul_share(
        LongHaulShareInput(airport_code="ANC", traffic_scope="passenger_only")
    )
    assert result.all_cargo.total_departures == 0
    assert result.cargo_distortion_warning is False


def test_threshold_is_configurable():
    result = analyze_long_haul_share(
        LongHaulShareInput(airport_code="ANC", distance_threshold_miles=100000)
    )
    assert result.passenger.long_haul_departures == 0
    assert result.all_cargo.long_haul_departures == 0
    assert result.cargo_distortion_warning is False
