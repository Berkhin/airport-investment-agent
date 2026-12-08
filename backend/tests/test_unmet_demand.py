"""Q4 - SFO unmet-demand proxy with OAK/SJC spillover.

Scenario: San Francisco (SFO) is capacity-constrained by its closely-spaced
runways. Nearby Bay Area airports OAK and SJC absorb overflow demand. The proxy
model must detect the shared basin, classify the bottleneck and always report
``confidence="medium"`` with an explicit proxy-methodology explanation.
"""
from __future__ import annotations

from app.analytics.schemas import UnmetDemandInput
from app.analytics.unmet_demand import estimate_unmet_demand


def test_sfo_proxy_index_is_bounded():
    result = estimate_unmet_demand(UnmetDemandInput(airport_code="SFO"))
    assert result.airport_code == "SFO"
    assert 0.0 <= result.unmet_demand_pressure_index <= 100.0
    assert len(result.factors) == 4


def test_sfo_bottleneck_is_airspace_runway():
    result = estimate_unmet_demand(UnmetDemandInput(airport_code="SFO"))
    assert result.bottleneck_type == "airspace_runway"


def test_sfo_detects_bay_area_catchment():
    result = estimate_unmet_demand(UnmetDemandInput(airport_code="SFO"))
    assert set(result.catchment_airports) == {"OAK", "SJC"}


def test_catchment_can_be_disabled():
    result = estimate_unmet_demand(
        UnmetDemandInput(airport_code="SFO", include_catchment_airports=False)
    )
    assert result.catchment_airports == []


def test_confidence_is_medium_with_proxy_explanation():
    result = estimate_unmet_demand(UnmetDemandInput(airport_code="SFO"))
    assert result.confidence == "medium"
    reason = result.confidence_reason.lower()
    assert "proxy" in reason
    assert "o&d" in reason or "midt" in reason or "sabre" in reason


def test_us_benchmarks_are_present():
    result = estimate_unmet_demand(UnmetDemandInput(airport_code="SFO"))
    for key in (
        "median_load_factor_pct",
        "avg_domestic_fare_usd",
        "avg_delayed_departures_pct",
        "avg_gdp_events_annual",
    ):
        assert key in result.us_benchmarks


def test_unknown_airport_degrades_gracefully():
    result = estimate_unmet_demand(UnmetDemandInput(airport_code="ZZZ"))
    assert result.unmet_demand_pressure_index == 0.0
    assert result.confidence == "low"
    assert any("ZZZ" in lim for lim in result.limitations)


def _spillover(result) -> float:
    return next(f.value for f in result.factors if f.name == "catchment_spillover")


def test_sfo_spillover_exceeds_oak_spillover():
    """The constrained hub (SFO) must show more spillover pressure than the
    cheaper recipient airport (OAK) — the proxy must not be inverted."""
    sfo = estimate_unmet_demand(UnmetDemandInput(airport_code="SFO"))
    oak = estimate_unmet_demand(UnmetDemandInput(airport_code="OAK"))
    assert _spillover(sfo) > _spillover(oak)
