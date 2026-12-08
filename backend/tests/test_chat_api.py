"""Phase 3 - POST /api/chat contract + multi-turn follow-up tests.

Runs the FastAPI app with the offline MockLLMClient (no API key / provider
forced to "mock") and verifies the exact ``ChatResponse`` contract for the four
benchmark questions plus a multi-turn re-weighting follow-up.

The FAA / OpenSky endpoints are pointed at a closed local port so the live
clients degrade fast and deterministically instead of hitting the network.
"""
from __future__ import annotations

import os

# Force the deterministic offline client *before* importing the app.
os.environ["LLM_PROVIDER"] = "mock"
os.environ["GOOGLE_API_KEY"] = ""
os.environ.setdefault("FAA_NAS_STATUS_URL", "http://127.0.0.1:9/nas-status")
os.environ.setdefault("OPENSKY_BASE_URL", "http://127.0.0.1:9/opensky")

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402

# The four assignment questions (VERBATIM from the brief) -> expected card type.
BENCHMARKS = [
    (
        "Which airports in New England are strong candidates for terminal expansion?",
        "ranking_table",
    ),
    (
        "Compare LA and Santa Ana airport congestion levels.",
        "comparison_matrix",
    ),
    (
        "What is the percentage of long haul flights out of Anchorage airport?",
        "long_haul_breakdown",
    ),
    (
        "What is the unmet flight demand in SFO airport and why?",
        "unmet_demand_proxy",
    ),
]


@pytest.fixture()
def client() -> TestClient:
    return TestClient(app)


@pytest.mark.parametrize("question,expected_card", BENCHMARKS)
def test_benchmark_question_contract(client: TestClient, question: str, expected_card: str) -> None:
    resp = client.post("/api/chat", json={"message": question})
    assert resp.status_code == 200, resp.text

    body = resp.json()

    # --- top-level contract -------------------------------------------
    assert body["session_id"]
    assert body["answer_markdown"].strip()
    assert body["confidence"] in {"high", "medium", "low"}
    assert "Direct Takeaway" in body["answer_markdown"]

    # --- provenance / assumptions / follow-ups ------------------------
    assert body["provenance"], "provenance must be non-empty"
    for prov in body["provenance"]:
        assert {"source", "mode", "as_of_date"} <= set(prov)
        assert prov["mode"] in {"live", "cached_snapshot", "hybrid", "unavailable"}
    assert body["assumptions"], "assumptions must be non-empty"
    assert 2 <= len(body["suggested_followups"]) <= 3

    # --- evidence cards -----------------------------------------------
    cards = body["evidence_cards"]
    assert cards, "at least one evidence card expected"
    assert cards[0]["card_type"] == expected_card
    assert isinstance(cards[0]["data"], dict)
    assert cards[0]["data"], "card data must not be empty"
    for card in cards:
        assert card["card_type"] in {
            "ranking_table",
            "comparison_matrix",
            "long_haul_breakdown",
            "unmet_demand_proxy",
            "live_status",
        }
        assert card["title"]

    # --- deterministic numeric grounding ------------------------------
    assert body["numeric_verification"]["status"] == "verified", body[
        "numeric_verification"
    ]


def test_live_status_card_type(client: TestClient) -> None:
    resp = client.post(
        "/api/chat", json={"message": "Get live FAA status for BOS, LAX and SFO."}
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["evidence_cards"][0]["card_type"] == "live_status"


def test_multiturn_followup_reweights_and_changes_score(client: TestClient) -> None:
    first = client.post(
        "/api/chat",
        json={
            "message": (
                "Which airports in New England are strong candidates for "
                "terminal expansion?"
            )
        },
    ).json()
    session_id = first["session_id"]
    assert first["evidence_cards"][0]["card_type"] == "ranking_table"

    base_card = first["evidence_cards"][0]["data"]
    base_scores = {a["iata"]: a["aiai_score"] for a in base_card["ranked_airports"]}
    assert "BOS" in base_scores

    second = client.post(
        "/api/chat",
        json={
            "message": "Recalculate New England ranking with double weight on congestion",
            "session_id": session_id,
        },
    ).json()

    # Same session reused for context.
    assert second["session_id"] == session_id
    assert second["evidence_cards"][0]["card_type"] == "ranking_table"

    heavy_card = second["evidence_cards"][0]["data"]
    heavy_scores = {a["iata"]: a["aiai_score"] for a in heavy_card["ranked_airports"]}

    # The re-weighting must actually change at least one airport's AIAI score.
    assert set(base_scores) == set(heavy_scores)
    assert any(
        abs(base_scores[code] - heavy_scores[code]) > 0.01 for code in base_scores
    ), "doubling the congestion weight should change the AIAI scores"

    # The normalised congestion weight now exceeds the demand weight.
    weights = heavy_card["weights"]
    assert weights["congestion"] > weights["demand"]
