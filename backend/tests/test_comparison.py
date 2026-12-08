"""Q2 - LAX vs SNA comparison with the noise/curfew cap.

Scenario: an investor compares LAX and SNA (both in the Greater LA basin). SNA
is noise-curfew restricted, so the tool must surface the regulatory flag and add
an explicit assumption/limitation that growth is capped by municipal agreement.
"""
from __future__ import annotations

from app.analytics.comparison import compare_airports
from app.analytics.schemas import CompareAirportsInput


def test_lax_vs_sna_matrix_and_flags():
    result = compare_airports(CompareAirportsInput(airport_codes=["LAX", "SNA"]))

    assert len(result.comparison_matrix) == 2
    by_code = {row.iata: row for row in result.comparison_matrix}

    assert by_code["SNA"].noise_curfew_flag == 1
    assert by_code["LAX"].noise_curfew_flag == 0
    assert "noise_curfew" in result.regulatory_flags["SNA"]

    for row in result.comparison_matrix:
        assert 0.0 <= row.aiai_score <= 100.0
        assert row.live_faa_status is not None


def test_noise_curfew_warning_is_added():
    result = compare_airports(CompareAirportsInput(airport_codes=["LAX", "SNA"]))
    joined = " ".join(result.assumptions + result.limitations).lower()
    assert "curfew" in joined or "municipal" in joined
    assert "cap" in joined


def test_congestion_delta_is_computed():
    result = compare_airports(CompareAirportsInput(airport_codes=["LAX", "SNA"]))
    metrics = {d.metric for d in result.congestion_delta}
    assert "delayed_departures_pct" in metrics
    assert "avg_delay_minutes" in metrics
    for delta in result.congestion_delta:
        assert delta.delta >= 0.0
        assert delta.higher_airport in {"LAX", "SNA"}


def test_metro_peers_are_surfaced():
    result = compare_airports(
        CompareAirportsInput(airport_codes=["LAX", "SNA"], include_metro_peers=True)
    )
    assert {"BUR", "ONT", "LGB"}.issubset(set(result.metro_peers))


def test_metro_peers_can_be_excluded():
    result = compare_airports(
        CompareAirportsInput(airport_codes=["LAX", "SNA"], include_metro_peers=False)
    )
    assert result.metro_peers == []


def test_sna_has_no_runway_constraint_badge():
    """SNA's curfew is regulatory, not a physical runway constraint (P1-7)."""
    result = compare_airports(CompareAirportsInput(airport_codes=["LAX", "SNA"]))
    by_code = {row.iata: row for row in result.comparison_matrix}
    assert by_code["SNA"].runway_constraint_note is None
    assert by_code["SNA"].regulatory_note
    assert "runway_constraint" not in result.regulatory_flags["SNA"]
    assert "noise_curfew" in result.regulatory_flags["SNA"]


def test_unknown_iata_is_flagged_in_limitations():
    result = compare_airports(CompareAirportsInput(airport_codes=["LAX", "ZZZ"]))
    joined = " ".join(result.limitations).upper()
    assert "ZZZ" in joined
