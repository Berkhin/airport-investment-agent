"""Q1 - New England ranking + dynamic weights.

Scenario: an investor asks to rank New England airports and then re-weights the
model. The tool must score them in a *national* context, filter out GA fields
below ``min_enplanements``, and expose a catalyst / risk per airport.
"""
from __future__ import annotations

from app.analytics.schemas import RankAirportsInput, ScoringWeights
from app.analytics.scoring import rank_airports_by_region

NEW_ENGLAND_STATES = ["MA", "CT", "RI", "NH", "VT", "ME"]


def test_new_england_ranking_is_bounded_and_ordered():
    result = rank_airports_by_region(
        RankAirportsInput(region_or_states=["New England"])
    )

    codes = [a.iata for a in result.ranked_airports]
    # BOS/BDL/PVD/MHT/PWM/BTV pass the 250k filter; ORH (150k) is excluded.
    assert "ORH" not in codes
    assert set(codes) == {"BOS", "BDL", "PVD", "MHT", "PWM", "BTV"}

    for airport in result.ranked_airports:
        assert 0.0 <= airport.aiai_score <= 100.0
        for index in (
            airport.demand_index,
            airport.congestion_index,
            airport.yield_potential_index,
            airport.headroom_index,
        ):
            assert 0.0 <= index <= 100.0
        assert airport.primary_catalyst
        assert airport.primary_risk
        assert airport.live_faa_status is not None

    # Descending order and BOS as the dominant New England hub.
    scores = [a.aiai_score for a in result.ranked_airports]
    assert scores == sorted(scores, reverse=True)
    assert result.ranked_airports[0].iata == "BOS"


def test_state_code_input_matches_region_name():
    by_region = rank_airports_by_region(
        RankAirportsInput(region_or_states=["New England"])
    )
    by_states = rank_airports_by_region(
        RankAirportsInput(region_or_states=NEW_ENGLAND_STATES)
    )
    assert {a.iata for a in by_region.ranked_airports} == {
        a.iata for a in by_states.ranked_airports
    }


def test_min_enplanements_filter_is_respected():
    result = rank_airports_by_region(
        RankAirportsInput(region_or_states=["New England"], min_enplanements=0)
    )
    codes = [a.iata for a in result.ranked_airports]
    assert "ORH" in codes  # the sub-250k GA field reappears when the filter is off


def test_weights_are_normalised_to_one():
    result = rank_airports_by_region(
        RankAirportsInput(
            region_or_states=["New England"],
            weights=ScoringWeights(
                demand=2.0, congestion=2.0, yield_potential=2.0, headroom=2.0
            ),
        )
    )
    w = result.weights
    assert abs((w.demand + w.congestion + w.yield_potential + w.headroom) - 1.0) < 1e-9
    assert abs(w.demand - 0.25) < 1e-9


def test_reweighting_changes_scores():
    baseline = rank_airports_by_region(
        RankAirportsInput(region_or_states=["New England"])
    )
    demand_heavy = rank_airports_by_region(
        RankAirportsInput(
            region_or_states=["New England"],
            weights=ScoringWeights(
                demand=0.70, congestion=0.10, yield_potential=0.10, headroom=0.10
            ),
        )
    )
    base = {a.iata: a.aiai_score for a in baseline.ranked_airports}
    heavy = {a.iata: a.aiai_score for a in demand_heavy.ranked_airports}
    assert any(abs(base[c] - heavy[c]) > 0.01 for c in base)
