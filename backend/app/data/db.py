"""SQLite connection & query helpers.

The database holds four tables that back the deterministic analytics layer:

* ``airports``                - static airport reference + regulatory flags
* ``airport_annual_metrics``  - US DOT / BTS annual performance snapshot
* ``route_segments``          - T-100 segment rows (passenger vs all-cargo)
* ``api_cache``               - TTL cache for the live data clients

Every helper is idempotent so ``seed_data.py`` can be re-run safely. ``init_db``
also detects a legacy schema (the pre-refactor ``airports``/``cache`` tables) and
resets it, so an old ``aviation.db`` is upgraded transparently.
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from ..config import get_settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS airports (
    iata                    TEXT PRIMARY KEY,
    icao                    TEXT NOT NULL UNIQUE,
    name                    TEXT NOT NULL,
    city                    TEXT NOT NULL,
    state                   TEXT NOT NULL,
    region                  TEXT NOT NULL,
    metro_basin             TEXT,
    hub_size                TEXT NOT NULL,
    lat                     REAL NOT NULL,
    lon                     REAL NOT NULL,
    runway_count            INTEGER,
    gate_count              INTEGER,
    noise_curfew_flag       INTEGER DEFAULT 0,
    slot_controlled_flag    INTEGER DEFAULT 0,
    runway_constraint_note  TEXT,
    regulatory_note         TEXT
);

CREATE TABLE IF NOT EXISTS airport_annual_metrics (
    iata                        TEXT PRIMARY KEY REFERENCES airports(iata),
    period                      TEXT NOT NULL,
    enplanements                INTEGER,
    enplanements_yoy_pct        REAL,
    avg_load_factor_pct         REAL,
    delayed_departures_pct      REAL,
    avg_delay_minutes           REAL,
    gdp_events_annual           INTEGER,
    avg_domestic_fare_usd       REAL,
    intl_passenger_share_pct    REAL,
    source_name                 TEXT NOT NULL,
    as_of_date                  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS route_segments (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,
    origin_iata             TEXT NOT NULL REFERENCES airports(iata),
    dest_iata               TEXT NOT NULL,
    dest_country            TEXT NOT NULL,
    distance_miles          REAL NOT NULL,
    service_class           TEXT NOT NULL,
    departures_performed    INTEGER NOT NULL,
    seats                   INTEGER NOT NULL,
    passengers              INTEGER NOT NULL,
    freight_tons            REAL DEFAULT 0,
    period                  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS api_cache (
    cache_key       TEXT PRIMARY KEY,
    payload_json    TEXT NOT NULL,
    fetched_at      TEXT NOT NULL,
    ttl_seconds     INTEGER NOT NULL
);
"""

AIRPORT_COLUMNS = [
    "iata", "icao", "name", "city", "state", "region", "metro_basin", "hub_size",
    "lat", "lon", "runway_count", "gate_count", "noise_curfew_flag",
    "slot_controlled_flag", "runway_constraint_note", "regulatory_note",
]

METRIC_COLUMNS = [
    "iata", "period", "enplanements", "enplanements_yoy_pct", "avg_load_factor_pct",
    "delayed_departures_pct", "avg_delay_minutes", "gdp_events_annual",
    "avg_domestic_fare_usd", "intl_passenger_share_pct", "source_name", "as_of_date",
]

ROUTE_COLUMNS = [
    "origin_iata", "dest_iata", "dest_country", "distance_miles", "service_class",
    "departures_performed", "seats", "passengers", "freight_tons", "period",
]

_LEGACY_TABLES = ("airports", "cache", "airport_annual_metrics", "route_segments", "api_cache")


def _db_path() -> Path:
    path = Path(get_settings().database_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


@contextmanager
def get_connection() -> Iterator[sqlite3.Connection]:
    """Yield a row-factory enabled SQLite connection."""
    conn = sqlite3.connect(_db_path())
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def _reset_legacy_schema(conn: sqlite3.Connection) -> None:
    """Drop pre-refactor tables when the ``airports`` schema is outdated."""
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='airports'"
    ).fetchone()
    if not row:
        return
    columns = {r[1] for r in conn.execute("PRAGMA table_info(airports)").fetchall()}
    if {"region", "metro_basin", "regulatory_note"} <= columns:
        return  # already the new schema
    for table in _LEGACY_TABLES:
        conn.execute(f"DROP TABLE IF EXISTS {table}")


def init_db() -> None:
    """Create the four tables if they do not exist (idempotent)."""
    with get_connection() as conn:
        _reset_legacy_schema(conn)
        conn.executescript(SCHEMA)


# ---------------------------------------------------------------------------
# Airport reference helpers
# ---------------------------------------------------------------------------
def fetch_airport(iata: str) -> dict[str, Any] | None:
    """Return a single airport row as a dict, or ``None``."""
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM airports WHERE iata = ?", (iata.upper(),)
        ).fetchone()
    return dict(row) if row else None


def fetch_airports(iata_codes: list[str] | None = None) -> list[dict[str, Any]]:
    """Return airport rows.

    ``None`` returns the whole catalogue; an **explicit empty list** returns
    ``[]`` (never the entire table), so a caller that resolved zero codes does
    not accidentally receive every airport.
    """
    if iata_codes is not None and not iata_codes:
        return []
    with get_connection() as conn:
        if iata_codes is None:
            rows = conn.execute("SELECT * FROM airports ORDER BY iata").fetchall()
            return [dict(r) for r in rows]
        placeholders = ",".join("?" for _ in iata_codes)
        rows = conn.execute(
            f"SELECT * FROM airports WHERE iata IN ({placeholders})",
            [c.upper() for c in iata_codes],
        ).fetchall()
    by_code = {r["iata"]: dict(r) for r in rows}
    return [by_code[c.upper()] for c in iata_codes if c.upper() in by_code]


def list_airports() -> list[dict[str, Any]]:
    return fetch_airports()


def fetch_airports_by_region(region_or_states: list[str]) -> list[dict[str, Any]]:
    """Return airports matching any region name *or* state code in the list.

    Region matching is case-insensitive (``LOWER(region) = LOWER(?)``) so
    ``"new england"`` and ``"New England"`` resolve identically.
    """
    if not region_or_states:
        return []
    placeholders = ",".join("?" for _ in region_or_states)
    params = [str(r).lower() for r in region_or_states] + [
        str(s).upper() for s in region_or_states
    ]
    with get_connection() as conn:
        rows = conn.execute(
            f"SELECT * FROM airports WHERE LOWER(region) IN ({placeholders}) "
            f"OR state IN ({placeholders}) ORDER BY iata",
            params,
        ).fetchall()
    return [dict(r) for r in rows]


def fetch_airports_by_basin(metro_basin: str) -> list[dict[str, Any]]:
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM airports WHERE metro_basin = ? ORDER BY iata",
            (metro_basin,),
        ).fetchall()
    return [dict(r) for r in rows]


def upsert_airport(record: dict[str, Any]) -> None:
    """Insert or replace an airport record (idempotent seeding)."""
    values = [record.get(c) for c in AIRPORT_COLUMNS]
    placeholders = ",".join("?" for _ in AIRPORT_COLUMNS)
    with get_connection() as conn:
        conn.execute(
            f"INSERT OR REPLACE INTO airports ({','.join(AIRPORT_COLUMNS)}) "
            f"VALUES ({placeholders})",
            values,
        )


# ---------------------------------------------------------------------------
# Annual metrics helpers
# ---------------------------------------------------------------------------
def upsert_metrics(record: dict[str, Any]) -> None:
    values = [record.get(c) for c in METRIC_COLUMNS]
    placeholders = ",".join("?" for _ in METRIC_COLUMNS)
    with get_connection() as conn:
        conn.execute(
            f"INSERT OR REPLACE INTO airport_annual_metrics ({','.join(METRIC_COLUMNS)}) "
            f"VALUES ({placeholders})",
            values,
        )


def fetch_metrics(iata: str) -> dict[str, Any] | None:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM airport_annual_metrics WHERE iata = ?", (iata.upper(),)
        ).fetchone()
    return dict(row) if row else None


def fetch_all_metrics() -> list[dict[str, Any]]:
    with get_connection() as conn:
        rows = conn.execute("SELECT * FROM airport_annual_metrics ORDER BY iata").fetchall()
    return [dict(r) for r in rows]


def fetch_metrics_map() -> dict[str, dict[str, Any]]:
    """Return ``{iata: metrics_row}`` for the whole population."""
    return {row["iata"]: row for row in fetch_all_metrics()}


# ---------------------------------------------------------------------------
# Route segment helpers
# ---------------------------------------------------------------------------
def replace_route_segments(origin_iata: str, rows: list[dict[str, Any]]) -> None:
    """Replace all route segments for an origin (idempotent seeding)."""
    with get_connection() as conn:
        conn.execute("DELETE FROM route_segments WHERE origin_iata = ?", (origin_iata.upper(),))
        for row in rows:
            values = [row.get(c) for c in ROUTE_COLUMNS]
            placeholders = ",".join("?" for _ in ROUTE_COLUMNS)
            conn.execute(
                f"INSERT INTO route_segments ({','.join(ROUTE_COLUMNS)}) "
                f"VALUES ({placeholders})",
                values,
            )


def fetch_route_segments(origin_iata: str) -> list[dict[str, Any]]:
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM route_segments WHERE origin_iata = ? ORDER BY departures_performed DESC",
            (origin_iata.upper(),),
        ).fetchall()
    return [dict(r) for r in rows]


# ---------------------------------------------------------------------------
# TTL cache helpers (backed by the ``api_cache`` table)
# ---------------------------------------------------------------------------
def cache_get(key: str, ttl_seconds: int | None = None) -> Any | None:
    """Return the cached payload if fresh, else ``None``.

    When ``ttl_seconds`` is omitted the TTL stored alongside the entry is used.
    """
    with get_connection() as conn:
        row = conn.execute(
            "SELECT payload_json, fetched_at, ttl_seconds FROM api_cache WHERE cache_key = ?",
            (key,),
        ).fetchone()
    if not row:
        return None
    ttl = ttl_seconds if ttl_seconds is not None else row["ttl_seconds"]
    try:
        fetched = datetime.fromisoformat(row["fetched_at"])
    except (TypeError, ValueError):
        return None
    if fetched.tzinfo is None:
        fetched = fetched.replace(tzinfo=timezone.utc)
    age = (datetime.now(timezone.utc) - fetched).total_seconds()
    if age > ttl:
        return None
    return json.loads(row["payload_json"])


def cache_set(key: str, payload: Any, ttl_seconds: int = 300) -> None:
    with get_connection() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO api_cache (cache_key, payload_json, fetched_at, ttl_seconds) "
            "VALUES (?, ?, ?, ?)",
            (key, json.dumps(payload), datetime.now(timezone.utc).isoformat(), ttl_seconds),
        )


def cache_age(key: str) -> float | None:
    """Seconds since the key was stored, or ``None`` if absent."""
    with get_connection() as conn:
        row = conn.execute(
            "SELECT fetched_at FROM api_cache WHERE cache_key = ?", (key,)
        ).fetchone()
    if not row:
        return None
    try:
        fetched = datetime.fromisoformat(row["fetched_at"])
    except (TypeError, ValueError):
        return None
    if fetched.tzinfo is None:
        fetched = fetched.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - fetched).total_seconds()
