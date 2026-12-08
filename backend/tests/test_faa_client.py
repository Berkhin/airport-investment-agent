"""P0-3 - Real FAA NAS Status XML parser tests.

Uses a realistic multi-block fixture (an active GDP, a Ground Stop, an
Arrival/Departure delay and an Airport Closure) to prove all four event types
are parsed accurately, and verifies that an unreachable feed degrades to
``unavailable`` rather than masquerading as a fresh ``cached`` snapshot.
"""
from __future__ import annotations

from app.data.faa_client import CACHE_KEY, _parse_xml, get_nas_status

FAA_XML = """<?xml version="1.0" encoding="UTF-8"?>
<AIRPORT_STATUS_INFORMATION>
  <Update_Time>2025-12-31T15:45:00Z</Update_Time>
  <Delay_type>
    <Name>Ground Delay</Name>
    <Ground_Delay_List>
      <Ground_Delay>
        <ARPT>ORD</ARPT>
        <Reason>WEATHER / THUNDERSTORMS</Reason>
        <Avg>46</Avg>
        <Max>75</Max>
      </Ground_Delay>
    </Ground_Delay_List>
  </Delay_type>
  <Delay_type>
    <Name>Ground Stop</Name>
    <Ground_Stop_List>
      <Program>
        <ARPT>DCA</ARPT>
        <Reason>WEATHER</Reason>
        <End_Time>2025-12-31T16:30:00Z</End_Time>
      </Program>
    </Ground_Stop_List>
  </Delay_type>
  <Delay_type>
    <Name>Arrival/Departure Delay</Name>
    <Arrival_Departure_Delay_List>
      <Delay>
        <ARPT>EWR</ARPT>
        <Reason>VOLUME</Reason>
        <Arrival_Departure>
          <Type>Departure</Type>
          <Min>16</Min>
          <Max>30</Max>
          <Trend>Increasing</Trend>
        </Arrival_Departure>
      </Delay>
    </Arrival_Departure_Delay_List>
  </Delay_type>
  <Delay_type>
    <Name>Airport Closure</Name>
    <Airport_Closure_List>
      <Airport>
        <ARPT>SNA</ARPT>
        <Reason>RUNWAY CLOSURE</Reason>
        <Start>2025-12-31T14:00:00Z</Start>
        <Reopen>2025-12-31T18:00:00Z</Reopen>
      </Airport>
    </Airport_Closure_List>
  </Delay_type>
</AIRPORT_STATUS_INFORMATION>
"""


def test_parses_all_four_event_types() -> None:
    statuses = _parse_xml(FAA_XML)
    by_iata = {s["iata"]: s for s in statuses}
    assert set(by_iata) == {"ORD", "DCA", "EWR", "SNA"}

    # Ground Delay Program.
    gdp = by_iata["ORD"]
    assert gdp["event_type"] == "ground_delay"
    assert gdp["gdp_active"] is True
    assert gdp["ground_stop"] is False
    assert gdp["min_delay"] == "46"
    assert gdp["max_delay"] == "75"
    assert "THUNDERSTORMS" in gdp["reason"]

    # Ground Stop.
    gs = by_iata["DCA"]
    assert gs["event_type"] == "ground_stop"
    assert gs["ground_stop"] is True
    assert gs["end_time"] == "2025-12-31T16:30:00Z"

    # Arrival/Departure delay.
    ad = by_iata["EWR"]
    assert ad["event_type"] == "arrival_departure_delay"
    assert ad["arrival_departure_type"] == "Departure"
    assert ad["min_delay"] == "16"
    assert ad["max_delay"] == "30"
    assert ad["trend"] == "Increasing"

    # Airport closure (SNA).
    closure = by_iata["SNA"]
    assert closure["event_type"] == "airport_closure"
    assert closure["start"] == "2025-12-31T14:00:00Z"
    assert closure["reopen"] == "2025-12-31T18:00:00Z"


def test_malformed_xml_returns_empty() -> None:
    assert _parse_xml("<not-valid") == []


def test_unreachable_feed_is_unavailable_not_cached(monkeypatch) -> None:
    """A network failure must surface as ``unavailable``, never ``cached``."""
    from app.config import get_settings
    from app.data.db import get_connection

    settings = get_settings()
    monkeypatch.setattr(
        settings, "faa_nas_status_url", "http://127.0.0.1:9/nas-status"
    )
    # Clear any cached payload so the network-failure path is exercised.
    with get_connection() as conn:
        conn.execute("DELETE FROM api_cache WHERE cache_key = ?", (CACHE_KEY,))

    data = get_nas_status(force_refresh=True)
    assert data["_source_kind"] == "unavailable"
    assert data["airports"] == []
