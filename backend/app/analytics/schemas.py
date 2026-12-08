"""Strict Pydantic v2 I/O models for every analytics tool.

This module is the single source of truth for the *contract* between the LLM
agent and the deterministic Python analytics layer. The agent never computes
numbers itself - it only fills these schemas and reads the results back.

Every tool returns a :class:`BaseToolOutput` envelope carrying ``provenance``,
``assumptions``, ``limitations`` and a ``confidence`` verdict, so the LLM never
has to invent metadata.
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator

from ..config import get_settings

# ---------------------------------------------------------------------------
# Shared envelope
# ---------------------------------------------------------------------------
class DataProvenance(BaseModel):
    """Traceability record attached to every tool result."""

    source: str = Field(..., description="Human readable source name, e.g. 'FAA NAS Status'.")
    mode: Literal["live", "cached_snapshot", "hybrid", "unavailable"] = Field(
        ..., description="How the data was obtained."
    )
    as_of_date: str = Field(..., description="ISO-8601 date (or timestamp) the data refers to.")
    coverage_note: str | None = Field(
        default=None, description="Free-form caveat about coverage / freshness."
    )


class BaseToolOutput(BaseModel):
    """Common envelope returned by every analytics tool."""

    provenance: list[DataProvenance] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    confidence: Literal["high", "medium", "low"] = "medium"
    confidence_reason: str = ""


# ---------------------------------------------------------------------------
# Tool 1 - rank_airports_by_region
# ---------------------------------------------------------------------------
def _settings_weights() -> dict[str, float]:
    """Default AIAI weights, sourced from ``Settings.scoring_weights``.

    Reading from settings (rather than hardcoding) means the ``WEIGHT_*`` env
    vars are actually honoured instead of being dead configuration.
    """
    return get_settings().scoring_weights


class ScoringWeights(BaseModel):
    """AIAI sub-index weights (auto-normalised to sum to 1.0 in Python)."""

    demand: float = Field(default_factory=lambda: _settings_weights()["demand"], ge=0.0)
    congestion: float = Field(
        default_factory=lambda: _settings_weights()["congestion"], ge=0.0
    )
    yield_potential: float = Field(
        default_factory=lambda: _settings_weights()["yield_potential"], ge=0.0
    )
    headroom: float = Field(
        default_factory=lambda: _settings_weights()["headroom"], ge=0.0
    )


class RankAirportsInput(BaseModel):
    region_or_states: list[str] = Field(
        ...,
        min_length=1,
        description="A region name ('New England') or a list of state codes (['MA','CT']).",
    )
    min_enplanements: int = Field(
        default=250_000, ge=0, description="Filter out GA / non-hub fields below this threshold."
    )
    weights: ScoringWeights | None = Field(
        default=None, description="Optional override of the AIAI sub-index weights."
    )


class RankedAirport(BaseModel):
    iata: str
    name: str
    state: str
    region: str
    hub_size: str
    enplanements: int | None = None
    aiai_score: float = Field(..., ge=0.0, le=100.0)
    demand_index: float = Field(..., ge=0.0, le=100.0)
    congestion_index: float = Field(..., ge=0.0, le=100.0)
    yield_potential_index: float = Field(..., ge=0.0, le=100.0)
    headroom_index: float = Field(..., ge=0.0, le=100.0)
    primary_catalyst: str
    primary_risk: str
    live_faa_status: str | None = None
    confidence: Literal["high", "medium", "low"] = "medium"


class RankAirportsOutput(BaseToolOutput):
    region_or_states: list[str]
    min_enplanements: int
    weights: ScoringWeights
    ranked_airports: list[RankedAirport] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Tool 2 - compare_airports
# ---------------------------------------------------------------------------
class CompareAirportsInput(BaseModel):
    airport_codes: list[str] = Field(..., min_length=2, max_length=5)
    include_metro_peers: bool = Field(
        default=False,
        description="Also surface sibling airports in the same metro basin as context.",
    )
    weights: ScoringWeights | None = Field(
        default=None,
        description=(
            "Optional AIAI sub-index weight override. Pass the same weights used "
            "for rank_airports_by_region so the comparison's aiai_score matches "
            "the ranking instead of reverting to the baseline weights."
        ),
    )

    @field_validator("airport_codes")
    @classmethod
    def _upper(cls, v: list[str]) -> list[str]:
        return [c.upper() for c in v]


class AirportComparisonRow(BaseModel):
    iata: str
    name: str
    delayed_departures_pct: float | None = None
    avg_delay_minutes: float | None = None
    gdp_events_annual: int | None = None
    avg_load_factor_pct: float | None = None
    live_faa_status: str | None = None
    aiai_score: float = Field(..., ge=0.0, le=100.0)
    noise_curfew_flag: int = 0
    slot_controlled_flag: int = 0
    runway_constraint_note: str | None = None
    regulatory_note: str | None = None


class CongestionDelta(BaseModel):
    metric: str
    delta: float
    unit: str
    higher_airport: str


class CompareAirportsOutput(BaseToolOutput):
    comparison_matrix: list[AirportComparisonRow] = Field(default_factory=list)
    congestion_delta: list[CongestionDelta] = Field(default_factory=list)
    regulatory_flags: dict[str, list[str]] = Field(default_factory=dict)
    metro_peers: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Tool 3 - analyze_long_haul_share
# ---------------------------------------------------------------------------
class LongHaulShareInput(BaseModel):
    airport_code: str
    distance_threshold_miles: int = Field(default=3000, ge=0)
    traffic_scope: Literal["split", "passenger_only", "all_flights"] = "split"

    @field_validator("airport_code")
    @classmethod
    def _upper(cls, v: str) -> str:
        return v.upper()


class LongHaulDestination(BaseModel):
    dest_iata: str
    dest_country: str
    distance_miles: float
    service_class: str
    departures_performed: int


class TrafficBucket(BaseModel):
    scope: Literal["passenger", "all_cargo"]
    total_departures: int = 0
    long_haul_departures: int = 0
    long_haul_departures_pct: float = 0.0
    long_haul_seats_pct: float | None = None


class LongHaulShareOutput(BaseToolOutput):
    airport_code: str
    distance_threshold_miles: int
    traffic_scope: str
    passenger: TrafficBucket
    all_cargo: TrafficBucket
    long_haul_departures_pct: float = 0.0
    long_haul_seats_pct: float | None = None
    top_long_haul_destinations: list[LongHaulDestination] = Field(default_factory=list)
    cargo_distortion_warning: bool = False


# ---------------------------------------------------------------------------
# Tool 4 - estimate_unmet_demand
# ---------------------------------------------------------------------------
class UnmetDemandInput(BaseModel):
    airport_code: str
    include_catchment_airports: bool = True

    @field_validator("airport_code")
    @classmethod
    def _upper(cls, v: str) -> str:
        return v.upper()


class ProxyFactor(BaseModel):
    name: str
    value: float
    us_benchmark: float
    interpretation: str


class UnmetDemandOutput(BaseToolOutput):
    airport_code: str
    unmet_demand_pressure_index: float = Field(..., ge=0.0, le=100.0)
    bottleneck_type: Literal["terminal", "airspace_runway", "regulatory", "mixed"]
    factors: list[ProxyFactor] = Field(default_factory=list)
    catchment_airports: list[str] = Field(default_factory=list)
    us_benchmarks: dict[str, float] = Field(default_factory=dict)


# ---------------------------------------------------------------------------
# Tool 5 - get_live_airport_status
# ---------------------------------------------------------------------------
class LiveStatusInput(BaseModel):
    airport_codes: list[str] = Field(..., min_length=1)

    @field_validator("airport_codes")
    @classmethod
    def _upper(cls, v: list[str]) -> list[str]:
        return [c.upper() for c in v]


class LiveAirportStatus(BaseModel):
    iata: str
    status: str
    delay_type: str | None = None
    ground_stop: bool = False
    gdp_active: bool = False
    min_delay: str | None = None
    max_delay: str | None = None
    reason: str | None = None
    aircraft_count: int | None = None


class LiveStatusOutput(BaseToolOutput):
    fetched_at_utc: str
    statuses: list[LiveAirportStatus] = Field(default_factory=list)
