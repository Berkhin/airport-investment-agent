"""Idempotent seeding script for the SQLite database.

Populates the four tables with a US DOT / BTS-grounded baseline snapshot:

* ``airports``               - reference data + regulatory / infrastructure flags
* ``airport_annual_metrics`` - TTM enplanements, load factor, delays, GDP events, fares
* ``route_segments``         - T-100 segment rows (passenger vs all-cargo) for the
  major hubs (ANC, BOS, LAX, SNA, SFO, JFK, ORD, SEA)

Run with::

    python -m app.data.seed_data

Re-running is safe: airports and metrics are upserted by IATA code and route
segments are replaced per origin.

Coverage is deliberately chosen to exercise every analytics tool:

* New England (BOS/BDL/PVD/MHT/PWM/BTV) plus a sub-250k GA field (ORH) to prove
  the ``min_enplanements`` filter.
* Greater LA basin (LAX/SNA/BUR/ONT/LGB) with SNA noise-curfew flagged.
* Alaska (ANC, ICAO ``PANC``) with a passenger vs all-cargo route split.
* SF Bay Area (SFO/OAK/SJC) with SFO's closely-spaced-runway constraint note.
* National benchmark peers (JFK/LGA/DCA/ORD/ATL/DFW/DEN/SEA/MIA/PHX + more) so
  national min-max / percentile normalisation is meaningful.
"""
from __future__ import annotations

from .db import init_db, replace_route_segments, upsert_airport, upsert_metrics

PERIOD = "2025-Q4_TTM"
SOURCE_NAME = "US DOT/BTS T-100 & On-Time Performance (TTM)"
AS_OF_DATE = "2025-12-31"

# Fields: iata, icao, name, city, state, region, metro_basin, hub_size, lat, lon,
#         runway_count, gate_count, noise_curfew_flag, slot_controlled_flag,
#         runway_constraint_note
AIRPORTS: list[dict] = [
    # --- New England ------------------------------------------------------
    {"iata": "BOS", "icao": "KBOS", "name": "Boston Logan International", "city": "Boston", "state": "MA", "region": "New England", "metro_basin": "Greater Boston", "hub_size": "Large", "lat": 42.3656, "lon": -71.0096, "runway_count": 6, "gate_count": 102, "noise_curfew_flag": 0, "slot_controlled_flag": 0, "runway_constraint_note": None},
    {"iata": "BDL", "icao": "KBDL", "name": "Bradley International", "city": "Hartford", "state": "CT", "region": "New England", "metro_basin": "Greater Hartford", "hub_size": "Medium", "lat": 41.9389, "lon": -72.6832, "runway_count": 2, "gate_count": 24, "noise_curfew_flag": 0, "slot_controlled_flag": 0, "runway_constraint_note": None},
    {"iata": "PVD", "icao": "KPVD", "name": "Rhode Island T.F. Green International", "city": "Providence", "state": "RI", "region": "New England", "metro_basin": "Greater Providence", "hub_size": "Medium", "lat": 41.7240, "lon": -71.4283, "runway_count": 2, "gate_count": 18, "noise_curfew_flag": 0, "slot_controlled_flag": 0, "runway_constraint_note": None},
    {"iata": "MHT", "icao": "KMHT", "name": "Manchester-Boston Regional", "city": "Manchester", "state": "NH", "region": "New England", "metro_basin": "Greater Boston", "hub_size": "Small", "lat": 42.9326, "lon": -71.4357, "runway_count": 2, "gate_count": 12, "noise_curfew_flag": 0, "slot_controlled_flag": 0, "runway_constraint_note": None},
    {"iata": "PWM", "icao": "KPWM", "name": "Portland International Jetport", "city": "Portland", "state": "ME", "region": "New England", "metro_basin": "Greater Portland", "hub_size": "Small", "lat": 43.6462, "lon": -70.3093, "runway_count": 2, "gate_count": 12, "noise_curfew_flag": 0, "slot_controlled_flag": 0, "runway_constraint_note": None},
    {"iata": "BTV", "icao": "KBTV", "name": "Burlington International", "city": "Burlington", "state": "VT", "region": "New England", "metro_basin": "Greater Burlington", "hub_size": "Small", "lat": 44.4719, "lon": -73.1533, "runway_count": 2, "gate_count": 11, "noise_curfew_flag": 0, "slot_controlled_flag": 0, "runway_constraint_note": None},
    {"iata": "ORH", "icao": "KORH", "name": "Worcester Regional", "city": "Worcester", "state": "MA", "region": "New England", "metro_basin": "Greater Boston", "hub_size": "Nonhub", "lat": 42.2673, "lon": -71.8757, "runway_count": 2, "gate_count": 5, "noise_curfew_flag": 0, "slot_controlled_flag": 0, "runway_constraint_note": None},

    # --- Greater LA basin -------------------------------------------------
    {"iata": "LAX", "icao": "KLAX", "name": "Los Angeles International", "city": "Los Angeles", "state": "CA", "region": "West Coast", "metro_basin": "Greater LA", "hub_size": "Large", "lat": 33.9416, "lon": -118.4085, "runway_count": 4, "gate_count": 132, "noise_curfew_flag": 0, "slot_controlled_flag": 0, "runway_constraint_note": None},
    {"iata": "SNA", "icao": "KSNA", "name": "John Wayne Airport", "city": "Santa Ana", "state": "CA", "region": "West Coast", "metro_basin": "Greater LA", "hub_size": "Medium", "lat": 33.6757, "lon": -117.8682, "runway_count": 2, "gate_count": 20, "noise_curfew_flag": 1, "slot_controlled_flag": 0, "runway_constraint_note": None, "regulatory_note": "John Wayne Settlement Agreement caps annual passenger throughput and imposes a curfew (no scheduled departures 22:00-07:00)."},
    {"iata": "BUR", "icao": "KBUR", "name": "Hollywood Burbank", "city": "Burbank", "state": "CA", "region": "West Coast", "metro_basin": "Greater LA", "hub_size": "Medium", "lat": 34.2007, "lon": -118.3587, "runway_count": 2, "gate_count": 14, "noise_curfew_flag": 1, "slot_controlled_flag": 0, "runway_constraint_note": None, "regulatory_note": "Burbank curfew and noise limits restrict late-night operations."},
    {"iata": "ONT", "icao": "KONT", "name": "Ontario International", "city": "Ontario", "state": "CA", "region": "West Coast", "metro_basin": "Greater LA", "hub_size": "Medium", "lat": 34.0560, "lon": -117.6012, "runway_count": 2, "gate_count": 25, "noise_curfew_flag": 0, "slot_controlled_flag": 0, "runway_constraint_note": None},
    {"iata": "LGB", "icao": "KLGB", "name": "Long Beach Airport", "city": "Long Beach", "state": "CA", "region": "West Coast", "metro_basin": "Greater LA", "hub_size": "Small", "lat": 33.8177, "lon": -118.1516, "runway_count": 3, "gate_count": 11, "noise_curfew_flag": 1, "slot_controlled_flag": 0, "runway_constraint_note": None, "regulatory_note": "Long Beach noise ordinance caps daily commercial slots."},

    # --- SF Bay Area ------------------------------------------------------
    {"iata": "SFO", "icao": "KSFO", "name": "San Francisco International", "city": "San Francisco", "state": "CA", "region": "West Coast", "metro_basin": "SF Bay Area", "hub_size": "Large", "lat": 37.6213, "lon": -122.3790, "runway_count": 4, "gate_count": 115, "noise_curfew_flag": 0, "slot_controlled_flag": 0, "runway_constraint_note": "Runways 28L/28R are closely spaced (750 ft); in fog/IMC the arrival rate drops from ~60 to ~30 per hour."},
    {"iata": "OAK", "icao": "KOAK", "name": "Oakland International", "city": "Oakland", "state": "CA", "region": "West Coast", "metro_basin": "SF Bay Area", "hub_size": "Medium", "lat": 37.7213, "lon": -122.2207, "runway_count": 4, "gate_count": 32, "noise_curfew_flag": 0, "slot_controlled_flag": 0, "runway_constraint_note": None},
    {"iata": "SJC", "icao": "KSJC", "name": "Norman Y. Mineta San Jose International", "city": "San Jose", "state": "CA", "region": "West Coast", "metro_basin": "SF Bay Area", "hub_size": "Medium", "lat": 37.3639, "lon": -121.9289, "runway_count": 2, "gate_count": 30, "noise_curfew_flag": 0, "slot_controlled_flag": 0, "runway_constraint_note": None},

    # --- Alaska -----------------------------------------------------------
    {"iata": "ANC", "icao": "PANC", "name": "Ted Stevens Anchorage International", "city": "Anchorage", "state": "AK", "region": "Alaska", "metro_basin": "Anchorage", "hub_size": "Large", "lat": 61.1743, "lon": -149.9962, "runway_count": 3, "gate_count": 30, "noise_curfew_flag": 0, "slot_controlled_flag": 0, "runway_constraint_note": None},

    # --- National benchmark peers ----------------------------------------
    {"iata": "JFK", "icao": "KJFK", "name": "John F. Kennedy International", "city": "New York", "state": "NY", "region": "Northeast", "metro_basin": "New York Metro", "hub_size": "Large", "lat": 40.6413, "lon": -73.7781, "runway_count": 4, "gate_count": 128, "noise_curfew_flag": 0, "slot_controlled_flag": 1, "runway_constraint_note": None},
    {"iata": "LGA", "icao": "KLGA", "name": "LaGuardia", "city": "New York", "state": "NY", "region": "Northeast", "metro_basin": "New York Metro", "hub_size": "Large", "lat": 40.7769, "lon": -73.8740, "runway_count": 2, "gate_count": 72, "noise_curfew_flag": 0, "slot_controlled_flag": 1, "runway_constraint_note": None},
    {"iata": "DCA", "icao": "KDCA", "name": "Ronald Reagan Washington National", "city": "Washington", "state": "VA", "region": "Mid-Atlantic", "metro_basin": "Baltimore-Washington", "hub_size": "Large", "lat": 38.8512, "lon": -77.0402, "runway_count": 3, "gate_count": 74, "noise_curfew_flag": 0, "slot_controlled_flag": 1, "runway_constraint_note": None},
    {"iata": "ORD", "icao": "KORD", "name": "Chicago O'Hare International", "city": "Chicago", "state": "IL", "region": "Midwest", "metro_basin": "Chicago Metro", "hub_size": "Large", "lat": 41.9742, "lon": -87.9073, "runway_count": 8, "gate_count": 191, "noise_curfew_flag": 0, "slot_controlled_flag": 0, "runway_constraint_note": None},
    {"iata": "ATL", "icao": "KATL", "name": "Hartsfield-Jackson Atlanta International", "city": "Atlanta", "state": "GA", "region": "Southeast", "metro_basin": "Atlanta Metro", "hub_size": "Large", "lat": 33.6407, "lon": -84.4277, "runway_count": 5, "gate_count": 192, "noise_curfew_flag": 0, "slot_controlled_flag": 0, "runway_constraint_note": None},
    {"iata": "DFW", "icao": "KDFW", "name": "Dallas/Fort Worth International", "city": "Dallas", "state": "TX", "region": "Southwest", "metro_basin": "Dallas-Fort Worth Metroplex", "hub_size": "Large", "lat": 32.8998, "lon": -97.0403, "runway_count": 7, "gate_count": 165, "noise_curfew_flag": 0, "slot_controlled_flag": 0, "runway_constraint_note": None},
    {"iata": "DEN", "icao": "KDEN", "name": "Denver International", "city": "Denver", "state": "CO", "region": "Mountain", "metro_basin": "Denver Metro", "hub_size": "Large", "lat": 39.8561, "lon": -104.6737, "runway_count": 6, "gate_count": 179, "noise_curfew_flag": 0, "slot_controlled_flag": 0, "runway_constraint_note": None},
    {"iata": "SEA", "icao": "KSEA", "name": "Seattle-Tacoma International", "city": "Seattle", "state": "WA", "region": "West Coast", "metro_basin": "Puget Sound", "hub_size": "Large", "lat": 47.4502, "lon": -122.3088, "runway_count": 3, "gate_count": 103, "noise_curfew_flag": 0, "slot_controlled_flag": 0, "runway_constraint_note": None},
    {"iata": "MIA", "icao": "KMIA", "name": "Miami International", "city": "Miami", "state": "FL", "region": "Southeast", "metro_basin": "Miami Metro", "hub_size": "Large", "lat": 25.7959, "lon": -80.2870, "runway_count": 4, "gate_count": 131, "noise_curfew_flag": 0, "slot_controlled_flag": 0, "runway_constraint_note": None},
    {"iata": "PHX", "icao": "KPHX", "name": "Phoenix Sky Harbor International", "city": "Phoenix", "state": "AZ", "region": "Southwest", "metro_basin": "Phoenix Metro", "hub_size": "Large", "lat": 33.4342, "lon": -112.0116, "runway_count": 3, "gate_count": 120, "noise_curfew_flag": 0, "slot_controlled_flag": 0, "runway_constraint_note": None},

    # --- Additional national spread --------------------------------------
    {"iata": "EWR", "icao": "KEWR", "name": "Newark Liberty International", "city": "Newark", "state": "NJ", "region": "Northeast", "metro_basin": "New York Metro", "hub_size": "Large", "lat": 40.6895, "lon": -74.1745, "runway_count": 3, "gate_count": 121, "noise_curfew_flag": 0, "slot_controlled_flag": 1, "runway_constraint_note": None},
    {"iata": "IAH", "icao": "KIAH", "name": "George Bush Intercontinental", "city": "Houston", "state": "TX", "region": "Southwest", "metro_basin": "Greater Houston", "hub_size": "Large", "lat": 29.9902, "lon": -95.3368, "runway_count": 5, "gate_count": 130, "noise_curfew_flag": 0, "slot_controlled_flag": 0, "runway_constraint_note": None},
    {"iata": "MCO", "icao": "KMCO", "name": "Orlando International", "city": "Orlando", "state": "FL", "region": "Southeast", "metro_basin": "Greater Orlando", "hub_size": "Large", "lat": 28.4312, "lon": -81.3081, "runway_count": 4, "gate_count": 129, "noise_curfew_flag": 0, "slot_controlled_flag": 0, "runway_constraint_note": None},
    {"iata": "CLT", "icao": "KCLT", "name": "Charlotte Douglas International", "city": "Charlotte", "state": "NC", "region": "Southeast", "metro_basin": "Charlotte Metro", "hub_size": "Large", "lat": 35.2144, "lon": -80.9473, "runway_count": 4, "gate_count": 115, "noise_curfew_flag": 0, "slot_controlled_flag": 0, "runway_constraint_note": None},
    {"iata": "LAS", "icao": "KLAS", "name": "Harry Reid International", "city": "Las Vegas", "state": "NV", "region": "Southwest", "metro_basin": "Las Vegas Valley", "hub_size": "Large", "lat": 36.0840, "lon": -115.1537, "runway_count": 4, "gate_count": 110, "noise_curfew_flag": 0, "slot_controlled_flag": 0, "runway_constraint_note": None},
    {"iata": "MSP", "icao": "KMSP", "name": "Minneapolis-Saint Paul International", "city": "Minneapolis", "state": "MN", "region": "Midwest", "metro_basin": "Twin Cities", "hub_size": "Large", "lat": 44.8848, "lon": -93.2223, "runway_count": 4, "gate_count": 131, "noise_curfew_flag": 0, "slot_controlled_flag": 0, "runway_constraint_note": None},
    {"iata": "DTW", "icao": "KDTW", "name": "Detroit Metropolitan Wayne County", "city": "Detroit", "state": "MI", "region": "Midwest", "metro_basin": "Metro Detroit", "hub_size": "Large", "lat": 42.2162, "lon": -83.3554, "runway_count": 6, "gate_count": 145, "noise_curfew_flag": 0, "slot_controlled_flag": 0, "runway_constraint_note": None},
    {"iata": "PHL", "icao": "KPHL", "name": "Philadelphia International", "city": "Philadelphia", "state": "PA", "region": "Mid-Atlantic", "metro_basin": "Delaware Valley", "hub_size": "Large", "lat": 39.8744, "lon": -75.2424, "runway_count": 4, "gate_count": 126, "noise_curfew_flag": 0, "slot_controlled_flag": 0, "runway_constraint_note": None},
    {"iata": "SLC", "icao": "KSLC", "name": "Salt Lake City International", "city": "Salt Lake City", "state": "UT", "region": "Mountain", "metro_basin": "Wasatch Front", "hub_size": "Large", "lat": 40.7899, "lon": -111.9791, "runway_count": 3, "gate_count": 78, "noise_curfew_flag": 0, "slot_controlled_flag": 0, "runway_constraint_note": None},
    {"iata": "SAN", "icao": "KSAN", "name": "San Diego International", "city": "San Diego", "state": "CA", "region": "West Coast", "metro_basin": "San Diego Metro", "hub_size": "Large", "lat": 32.7338, "lon": -117.1933, "runway_count": 1, "gate_count": 51, "noise_curfew_flag": 1, "slot_controlled_flag": 0, "runway_constraint_note": "Single runway with terrain-limited approach limits arrival throughput.", "regulatory_note": "Noise curfew restricts night operations."},
    {"iata": "IAD", "icao": "KIAD", "name": "Washington Dulles International", "city": "Washington", "state": "VA", "region": "Mid-Atlantic", "metro_basin": "Baltimore-Washington", "hub_size": "Large", "lat": 38.9531, "lon": -77.4565, "runway_count": 4, "gate_count": 139, "noise_curfew_flag": 0, "slot_controlled_flag": 0, "runway_constraint_note": None},
    {"iata": "TPA", "icao": "KTPA", "name": "Tampa International", "city": "Tampa", "state": "FL", "region": "Southeast", "metro_basin": "Tampa Bay", "hub_size": "Large", "lat": 27.9755, "lon": -82.5332, "runway_count": 3, "gate_count": 69, "noise_curfew_flag": 0, "slot_controlled_flag": 0, "runway_constraint_note": None},
    {"iata": "PDX", "icao": "KPDX", "name": "Portland International", "city": "Portland", "state": "OR", "region": "West Coast", "metro_basin": "Portland Metro", "hub_size": "Large", "lat": 45.5898, "lon": -122.5951, "runway_count": 3, "gate_count": 60, "noise_curfew_flag": 0, "slot_controlled_flag": 0, "runway_constraint_note": None},
    {"iata": "HNL", "icao": "PHNL", "name": "Daniel K. Inouye International", "city": "Honolulu", "state": "HI", "region": "Pacific", "metro_basin": "Oahu", "hub_size": "Large", "lat": 21.3187, "lon": -157.9225, "runway_count": 4, "gate_count": 60, "noise_curfew_flag": 0, "slot_controlled_flag": 0, "runway_constraint_note": None},
    {"iata": "BWI", "icao": "KBWI", "name": "Baltimore/Washington International", "city": "Baltimore", "state": "MD", "region": "Mid-Atlantic", "metro_basin": "Baltimore-Washington", "hub_size": "Large", "lat": 39.1774, "lon": -76.6684, "runway_count": 3, "gate_count": 78, "noise_curfew_flag": 0, "slot_controlled_flag": 0, "runway_constraint_note": None},
    {"iata": "MDW", "icao": "KMDW", "name": "Chicago Midway International", "city": "Chicago", "state": "IL", "region": "Midwest", "metro_basin": "Chicago Metro", "hub_size": "Medium", "lat": 41.7868, "lon": -87.7522, "runway_count": 5, "gate_count": 43, "noise_curfew_flag": 1, "slot_controlled_flag": 0, "runway_constraint_note": None, "regulatory_note": "Midway noise ordinance restricts night operations."},
    {"iata": "AUS", "icao": "KAUS", "name": "Austin-Bergstrom International", "city": "Austin", "state": "TX", "region": "Southwest", "metro_basin": "Greater Austin", "hub_size": "Medium", "lat": 30.1975, "lon": -97.6664, "runway_count": 2, "gate_count": 34, "noise_curfew_flag": 0, "slot_controlled_flag": 0, "runway_constraint_note": None},
    {"iata": "BNA", "icao": "KBNA", "name": "Nashville International", "city": "Nashville", "state": "TN", "region": "Southeast", "metro_basin": "Nashville Metro", "hub_size": "Medium", "lat": 36.1263, "lon": -86.6774, "runway_count": 4, "gate_count": 55, "noise_curfew_flag": 0, "slot_controlled_flag": 0, "runway_constraint_note": None},
    {"iata": "STL", "icao": "KSTL", "name": "St. Louis Lambert International", "city": "St. Louis", "state": "MO", "region": "Midwest", "metro_basin": "Greater St. Louis", "hub_size": "Medium", "lat": 38.7487, "lon": -90.3700, "runway_count": 4, "gate_count": 86, "noise_curfew_flag": 0, "slot_controlled_flag": 0, "runway_constraint_note": None},
    {"iata": "RDU", "icao": "KRDU", "name": "Raleigh-Durham International", "city": "Raleigh", "state": "NC", "region": "Southeast", "metro_basin": "Research Triangle", "hub_size": "Medium", "lat": 35.8801, "lon": -78.7880, "runway_count": 3, "gate_count": 45, "noise_curfew_flag": 0, "slot_controlled_flag": 0, "runway_constraint_note": None},
    {"iata": "SMF", "icao": "KSMF", "name": "Sacramento International", "city": "Sacramento", "state": "CA", "region": "West Coast", "metro_basin": "Sacramento Metro", "hub_size": "Medium", "lat": 38.6954, "lon": -121.5908, "runway_count": 2, "gate_count": 32, "noise_curfew_flag": 0, "slot_controlled_flag": 0, "runway_constraint_note": None},
    {"iata": "MSY", "icao": "KMSY", "name": "Louis Armstrong New Orleans International", "city": "New Orleans", "state": "LA", "region": "Southeast", "metro_basin": "Greater New Orleans", "hub_size": "Medium", "lat": 29.9934, "lon": -90.2580, "runway_count": 2, "gate_count": 35, "noise_curfew_flag": 0, "slot_controlled_flag": 0, "runway_constraint_note": None},
    {"iata": "FLL", "icao": "KFLL", "name": "Fort Lauderdale-Hollywood International", "city": "Fort Lauderdale", "state": "FL", "region": "Southeast", "metro_basin": "Miami Metro", "hub_size": "Large", "lat": 26.0742, "lon": -80.1506, "runway_count": 2, "gate_count": 66, "noise_curfew_flag": 0, "slot_controlled_flag": 0, "runway_constraint_note": None},
    {"iata": "PBI", "icao": "KPBI", "name": "Palm Beach International", "city": "West Palm Beach", "state": "FL", "region": "Southeast", "metro_basin": "Miami Metro", "hub_size": "Medium", "lat": 26.6832, "lon": -80.0956, "runway_count": 3, "gate_count": 25, "noise_curfew_flag": 0, "slot_controlled_flag": 0, "runway_constraint_note": None},
]

# Fields: iata, enplanements, enplanements_yoy_pct, avg_load_factor_pct,
#         delayed_departures_pct, avg_delay_minutes, gdp_events_annual,
#         avg_domestic_fare_usd, intl_passenger_share_pct
_METRIC_ROWS: list[tuple] = [
    ("BOS", 20_000_000, 5.0, 86.0, 20.0, 58.0, 120, 440.0, 20.0),
    ("BDL", 3_000_000, 4.0, 83.0, 15.0, 45.0, 40, 380.0, 8.0),
    ("PVD", 2_000_000, 3.5, 82.0, 14.0, 42.0, 35, 370.0, 6.0),
    ("MHT", 1_000_000, 3.0, 81.0, 13.0, 40.0, 30, 360.0, 4.0),
    ("PWM", 1_000_000, 4.0, 82.0, 13.0, 40.0, 28, 380.0, 5.0),
    ("BTV", 700_000, 3.5, 81.0, 12.0, 38.0, 25, 390.0, 4.0),
    ("ORH", 150_000, 2.0, 78.0, 11.0, 35.0, 15, 350.0, 2.0),
    ("LAX", 37_000_000, 4.0, 85.5, 21.0, 62.0, 140, 450.0, 25.0),
    ("SNA", 5_500_000, 3.5, 85.0, 16.0, 48.0, 50, 400.0, 8.0),
    ("BUR", 3_000_000, 3.0, 83.0, 15.0, 45.0, 35, 350.0, 5.0),
    ("ONT", 3_000_000, 4.0, 82.0, 14.0, 42.0, 30, 340.0, 5.0),
    ("LGB", 1_500_000, 3.0, 82.0, 13.0, 40.0, 25, 330.0, 4.0),
    ("SFO", 21_000_000, 4.5, 87.5, 22.0, 66.0, 155, 500.0, 35.0),
    ("OAK", 5_500_000, 3.0, 83.0, 16.0, 48.0, 45, 360.0, 10.0),
    ("SJC", 6_000_000, 4.0, 84.0, 15.0, 45.0, 40, 380.0, 12.0),
    ("ANC", 2_500_000, 3.0, 82.0, 14.0, 42.0, 30, 450.0, 12.0),
    ("JFK", 31_000_000, 3.5, 86.0, 23.0, 68.0, 160, 480.0, 45.0),
    ("LGA", 15_000_000, 3.0, 85.0, 25.0, 72.0, 180, 460.0, 5.0),
    ("DCA", 12_000_000, 3.5, 85.0, 20.0, 58.0, 100, 450.0, 5.0),
    ("ORD", 36_000_000, 3.8, 84.5, 22.0, 65.0, 150, 420.0, 15.0),
    ("ATL", 52_000_000, 4.5, 85.0, 18.5, 55.0, 120, 380.0, 12.0),
    ("DFW", 40_000_000, 5.2, 84.0, 19.0, 58.0, 110, 400.0, 10.0),
    ("DEN", 39_000_000, 6.0, 83.5, 20.0, 60.0, 130, 390.0, 8.0),
    ("SEA", 23_000_000, 5.0, 85.0, 18.0, 54.0, 85, 400.0, 15.0),
    ("MIA", 26_000_000, 4.2, 85.0, 20.0, 60.0, 100, 430.0, 50.0),
    ("PHX", 24_000_000, 5.0, 84.0, 18.0, 52.0, 80, 360.0, 6.0),
    ("EWR", 21_000_000, 3.0, 85.5, 24.0, 70.0, 170, 470.0, 40.0),
    ("IAH", 23_000_000, 4.8, 84.5, 19.0, 55.0, 90, 410.0, 20.0),
    ("MCO", 28_500_000, 6.5, 87.0, 16.0, 48.0, 60, 320.0, 10.0),
    ("CLT", 24_000_000, 5.5, 84.0, 17.0, 50.0, 75, 380.0, 8.0),
    ("LAS", 28_000_000, 5.5, 86.5, 17.0, 50.0, 70, 300.0, 8.0),
    ("MSP", 17_000_000, 4.0, 84.5, 18.0, 53.0, 90, 400.0, 10.0),
    ("DTW", 15_000_000, 3.5, 83.5, 17.0, 50.0, 70, 390.0, 12.0),
    ("PHL", 14_000_000, 3.8, 84.0, 19.0, 56.0, 95, 420.0, 18.0),
    ("SLC", 13_000_000, 5.0, 84.5, 16.0, 48.0, 60, 380.0, 6.0),
    ("SAN", 12_500_000, 4.5, 86.0, 18.0, 52.0, 70, 400.0, 8.0),
    ("IAD", 12_000_000, 4.0, 84.0, 17.0, 50.0, 65, 430.0, 30.0),
    ("TPA", 11_000_000, 5.5, 85.5, 15.0, 45.0, 45, 330.0, 6.0),
    ("PDX", 10_000_000, 4.0, 84.0, 16.0, 48.0, 50, 380.0, 8.0),
    ("HNL", 10_000_000, 4.0, 85.0, 14.0, 42.0, 35, 420.0, 25.0),
    ("BWI", 13_000_000, 4.0, 84.0, 16.0, 48.0, 55, 340.0, 5.0),
    ("MDW", 10_000_000, 3.5, 84.0, 18.0, 52.0, 60, 300.0, 3.0),
    ("AUS", 11_000_000, 6.5, 85.5, 17.0, 50.0, 55, 360.0, 6.0),
    ("BNA", 11_000_000, 6.0, 85.0, 16.0, 47.0, 50, 350.0, 5.0),
    ("STL", 7_500_000, 3.0, 83.0, 15.0, 45.0, 40, 360.0, 5.0),
    ("RDU", 7_000_000, 5.0, 84.0, 15.0, 45.0, 40, 370.0, 6.0),
    ("SMF", 6_500_000, 4.0, 83.0, 15.0, 45.0, 40, 360.0, 5.0),
    ("MSY", 7_000_000, 4.0, 83.0, 15.0, 45.0, 40, 360.0, 6.0),
    ("FLL", 17_500_000, 5.0, 85.0, 17.0, 50.0, 60, 320.0, 15.0),
    ("PBI", 3_500_000, 4.0, 84.0, 15.0, 45.0, 35, 340.0, 8.0),
]

METRICS: list[dict] = [
    {
        "iata": iata,
        "period": PERIOD,
        "enplanements": enplanements,
        "enplanements_yoy_pct": yoy,
        "avg_load_factor_pct": load_factor,
        "delayed_departures_pct": delayed,
        "avg_delay_minutes": delay_min,
        "gdp_events_annual": gdp,
        "avg_domestic_fare_usd": fare,
        "intl_passenger_share_pct": intl,
        "source_name": SOURCE_NAME,
        "as_of_date": AS_OF_DATE,
    }
    for (iata, enplanements, yoy, load_factor, delayed, delay_min, gdp, fare, intl) in _METRIC_ROWS
]

# ---------------------------------------------------------------------------
# Route segments (T-100). ANC is the canonical passenger-vs-cargo split case
# (Q3): passenger classes are F/L, all-cargo G/P. The other hubs model
# representative domestic + long-haul / international networks so the
# long-haul tool works for any gateway, not just Anchorage.
# ---------------------------------------------------------------------------
# Fields: dest, country, distance_miles, class, departures, seats, passengers, freight_tons
_ROUTES: dict[str, list[tuple]] = {
    # --- ANC: cargo hub (Passenger F/L vs All-Cargo G/P split) -----------
    "ANC": [
        ("SEA", "US", 1440.0, "F", 1200, 180_000, 150_000, 0.0),
        ("ORD", "US", 2850.0, "F", 300, 45_000, 38_000, 0.0),
        ("DEN", "US", 2400.0, "F", 250, 37_500, 32_000, 0.0),
        ("NRT", "JP", 3400.0, "L", 40, 10_000, 8_500, 0.0),   # seasonal long-haul pax
        ("HKG", "HK", 5000.0, "G", 500, 0, 0, 40_000.0),
        ("ICN", "KR", 3700.0, "G", 450, 0, 0, 35_000.0),
        ("NRT", "JP", 3400.0, "G", 400, 0, 0, 30_000.0),
        ("PVG", "CN", 4300.0, "G", 350, 0, 0, 28_000.0),
        ("TPE", "TW", 4700.0, "G", 300, 0, 0, 25_000.0),
    ],
    # --- BOS: East Coast domestic + transatlantic -----------------------
    "BOS": [
        ("JFK", "US", 190.0, "F", 1800, 130_000, 105_000, 0.0),
        ("DCA", "US", 400.0, "F", 1400, 120_000, 98_000, 0.0),
        ("ORD", "US", 850.0, "F", 900, 130_000, 110_000, 0.0),
        ("LAX", "US", 2610.0, "F", 420, 80_000, 70_000, 0.0),
        ("SFO", "US", 2700.0, "F", 380, 72_000, 62_000, 0.0),
        ("LHR", "GB", 3270.0, "F", 210, 58_000, 52_000, 0.0),
        ("FRA", "DE", 3800.0, "F", 120, 33_000, 29_000, 0.0),
    ],
    # --- LAX: transcon + transpacific long-haul -------------------------
    "LAX": [
        ("JFK", "US", 2475.0, "F", 1100, 240_000, 210_000, 0.0),
        ("ORD", "US", 1745.0, "F", 900, 190_000, 165_000, 0.0),
        ("SFO", "US", 340.0, "F", 2200, 200_000, 170_000, 0.0),
        ("SEA", "US", 950.0, "F", 1000, 160_000, 138_000, 0.0),
        ("HNL", "US", 2550.0, "F", 500, 120_000, 108_000, 0.0),
        ("SYD", "AU", 7485.0, "F", 90, 28_000, 25_000, 0.0),
        ("LHR", "GB", 5440.0, "F", 180, 60_000, 55_000, 0.0),
    ],
    # --- SNA: short-haul, noise-capped (no long-haul by design) ---------
    "SNA": [
        ("SFO", "US", 370.0, "F", 900, 90_000, 74_000, 0.0),
        ("SEA", "US", 980.0, "F", 500, 75_000, 62_000, 0.0),
        ("DEN", "US", 850.0, "F", 600, 95_000, 80_000, 0.0),
        ("DFW", "US", 1200.0, "F", 550, 90_000, 76_000, 0.0),
        ("ORD", "US", 1740.0, "F", 400, 66_000, 56_000, 0.0),
    ],
    # --- SFO: domestic + transpacific long-haul -------------------------
    "SFO": [
        ("LAX", "US", 340.0, "F", 2100, 190_000, 160_000, 0.0),
        ("JFK", "US", 2585.0, "F", 700, 150_000, 132_000, 0.0),
        ("ORD", "US", 1850.0, "F", 750, 150_000, 128_000, 0.0),
        ("SEA", "US", 680.0, "F", 900, 130_000, 110_000, 0.0),
        ("HND", "JP", 5150.0, "F", 140, 45_000, 41_000, 0.0),
        ("FRA", "DE", 5700.0, "F", 110, 33_000, 30_000, 0.0),
    ],
    # --- JFK: transcon + transatlantic ----------------------------------
    "JFK": [
        ("LAX", "US", 2475.0, "F", 1200, 250_000, 220_000, 0.0),
        ("SFO", "US", 2585.0, "F", 800, 165_000, 145_000, 0.0),
        ("ORD", "US", 740.0, "F", 1500, 180_000, 150_000, 0.0),
        ("LHR", "GB", 3450.0, "F", 280, 85_000, 80_000, 0.0),
        ("CDG", "FR", 3630.0, "F", 200, 62_000, 58_000, 0.0),
        ("DXB", "AE", 6840.0, "F", 120, 42_000, 40_000, 0.0),
    ],
    # --- ORD: central domestic + transatlantic --------------------------
    "ORD": [
        ("JFK", "US", 740.0, "F", 1500, 180_000, 150_000, 0.0),
        ("LAX", "US", 1745.0, "F", 1000, 195_000, 168_000, 0.0),
        ("SFO", "US", 1850.0, "F", 800, 155_000, 132_000, 0.0),
        ("LHR", "GB", 3950.0, "F", 190, 58_000, 54_000, 0.0),
        ("FRA", "DE", 4340.0, "F", 150, 46_000, 43_000, 0.0),
    ],
    # --- SEA: Pacific Northwest + transpacific --------------------------
    "SEA": [
        ("LAX", "US", 950.0, "F", 1100, 170_000, 145_000, 0.0),
        ("SFO", "US", 680.0, "F", 1000, 150_000, 128_000, 0.0),
        ("ORD", "US", 1720.0, "F", 700, 130_000, 110_000, 0.0),
        ("ANC", "US", 1440.0, "F", 500, 90_000, 76_000, 0.0),
        ("ICN", "KR", 5230.0, "F", 130, 45_000, 42_000, 0.0),
    ],
}

ROUTE_SEGMENTS: dict[str, list[dict]] = {
    origin: [
        {
            "origin_iata": origin,
            "dest_iata": dest,
            "dest_country": country,
            "distance_miles": distance,
            "service_class": service_class,
            "departures_performed": departures,
            "seats": seats,
            "passengers": passengers,
            "freight_tons": freight,
            "period": PERIOD,
        }
        for (dest, country, distance, service_class, departures, seats, passengers, freight) in rows
    ]
    for origin, rows in _ROUTES.items()
}


def seed() -> dict[str, int]:
    """Seed the database and return counts of rows written per table."""
    init_db()
    for record in AIRPORTS:
        upsert_airport(record)
    for record in METRICS:
        upsert_metrics(record)
    for origin, rows in ROUTE_SEGMENTS.items():
        replace_route_segments(origin, rows)
    return {
        "airports": len(AIRPORTS),
        "metrics": len(METRICS),
        "route_segments": sum(len(rows) for rows in ROUTE_SEGMENTS.values()),
    }


if __name__ == "__main__":
    counts = seed()
    print(
        f"Seeded {counts['airports']} airports, {counts['metrics']} metric rows, "
        f"{counts['route_segments']} route segments into the database."
    )
