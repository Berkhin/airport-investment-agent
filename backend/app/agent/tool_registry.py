"""Tool registry: maps Pydantic schemas to LLM function-calling tools.

Each entry pairs a JSON-schema tool definition (derived from the Pydantic
request model) with the deterministic Python callable that implements it. The
orchestrator uses this registry to (a) advertise tools to the LLM and
(b) dispatch tool calls back into the analytics layer.

The five registered tools are the exact contract names from the spec:

* ``rank_airports_by_region``
* ``compare_airports``
* ``analyze_long_haul_share``
* ``estimate_unmet_demand``
* ``get_live_airport_status``
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from pydantic import BaseModel


def _inline_json_schema(node: Any, defs: dict[str, Any]) -> Any:
    """Resolve ``$ref``/``$defs`` and drop ``title`` keys.

    Gemini's ``functionDeclarations`` schema does not understand JSON-Schema
    ``$ref``/``$defs`` indirection, so nested Pydantic models (e.g.
    ``ScoringWeights``) must be inlined before the schema is sent to the model.
    """
    if isinstance(node, dict):
        if "$ref" in node:
            name = str(node["$ref"]).split("/")[-1]
            resolved = _inline_json_schema(defs.get(name, {}), defs)
            extra = {k: v for k, v in node.items() if k != "$ref"}
            if extra and isinstance(resolved, dict):
                resolved = {**resolved, **extra}
            return resolved
        return {
            k: _inline_json_schema(v, defs)
            for k, v in node.items()
            if k not in ("$defs", "title")
        }
    if isinstance(node, list):
        return [_inline_json_schema(v, defs) for v in node]
    return node

from ..analytics.comparison import compare_airports
from ..analytics.live_status import get_live_airport_status
from ..analytics.long_haul import analyze_long_haul_share
from ..analytics.scoring import rank_airports_by_region
from ..analytics.schemas import (
    CompareAirportsInput,
    LiveStatusInput,
    LongHaulShareInput,
    RankAirportsInput,
    UnmetDemandInput,
)
from ..analytics.unmet_demand import estimate_unmet_demand


@dataclass
class ToolSpec:
    name: str
    description: str
    request_model: type[BaseModel]
    handler: Callable[[Any], BaseModel]

    def to_openai_tool(self) -> dict[str, Any]:
        """Return a provider-neutral (OpenAI-shaped) tool definition.

        The JSON schema is flattened so it contains no ``$ref``/``$defs``
        indirection, which Gemini's ``functionDeclarations`` cannot resolve.
        """
        raw = self.request_model.model_json_schema()
        defs = raw.get("$defs", {})
        schema = _inline_json_schema(raw, defs)
        schema.pop("title", None)
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": schema,
            },
        }


TOOL_REGISTRY: dict[str, ToolSpec] = {
    "rank_airports_by_region": ToolSpec(
        name="rank_airports_by_region",
        description=(
            "Rank commercial airports in a region (e.g. 'New England') or a set of "
            "state codes by the AIAI score (0-100). Computes four nationally-normalised "
            "sub-indices (demand, congestion, yield potential, headroom), a primary "
            "catalyst and a primary risk, and mixes live FAA status. Filters out GA "
            "fields below min_enplanements."
        ),
        request_model=RankAirportsInput,
        handler=rank_airports_by_region,
    ),
    "compare_airports": ToolSpec(
        name="compare_airports",
        description=(
            "Compare 2-5 airports side by side: delayed departures, average delay, GDP "
            "events, load factor, live FAA status and AIAI score, plus congestion deltas "
            "and regulatory flags (noise/curfew, slot control, runway constraints). Pass "
            "the same optional weights used for rank_airports_by_region so the AIAI scores "
            "stay consistent across cards."
        ),
        request_model=CompareAirportsInput,
        handler=compare_airports,
    ),
    "analyze_long_haul_share": ToolSpec(
        name="analyze_long_haul_share",
        description=(
            "Split an airport's long-haul traffic into Passenger (F/L) and All-Cargo "
            "(G/P) buckets, compute long-haul departure/seat shares and the top-5 "
            "long-haul destinations, and flag cargo distortion when cargo dominates."
        ),
        request_model=LongHaulShareInput,
        handler=analyze_long_haul_share,
    ),
    "estimate_unmet_demand": ToolSpec(
        name="estimate_unmet_demand",
        description=(
            "Estimate unmet demand pressure (0-100) for an airport using a 4-factor "
            "proxy model (seat saturation, fare premium, operational bottleneck, "
            "catchment spillover) and classify the bottleneck type."
        ),
        request_model=UnmetDemandInput,
        handler=estimate_unmet_demand,
    ),
    "get_live_airport_status": ToolSpec(
        name="get_live_airport_status",
        description=(
            "Return live FAA NAS status (delays, Ground Delay Programs, Ground Stops) "
            "and optional OpenSky traffic density for one or more airports."
        ),
        request_model=LiveStatusInput,
        handler=get_live_airport_status,
    ),
}


def get_tool_definitions() -> list[dict[str, Any]]:
    """Return all tools in OpenAI function-calling format."""
    return [spec.to_openai_tool() for spec in TOOL_REGISTRY.values()]


def dispatch_tool(name: str, arguments: dict[str, Any]) -> BaseModel:
    """Validate arguments against the tool's schema and run the handler."""
    if name not in TOOL_REGISTRY:
        raise KeyError(f"Unknown tool: {name}")
    spec = TOOL_REGISTRY[name]
    request = spec.request_model.model_validate(arguments)
    return spec.handler(request)
