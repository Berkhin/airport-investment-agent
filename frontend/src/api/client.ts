// Typed API client for the Airport Investment Agent backend.
// Mirrors the backend `ChatResponse` contract (backend/app/api/chat.py).

export type Confidence = "high" | "medium" | "low";
export type ProvenanceMode = "live" | "cached_snapshot" | "hybrid";

export interface DataProvenance {
  source: string;
  mode: ProvenanceMode;
  as_of_date: string;
  coverage_note?: string | null;
}

export type CardType =
  | "ranking_table"
  | "comparison_matrix"
  | "long_haul_breakdown"
  | "unmet_demand_proxy"
  | "live_status";

export interface EvidenceCard {
  card_type: CardType;
  title: string;
  data: Record<string, unknown>;
}

export type NumericVerificationStatus = "verified" | "warning" | "skipped";

export interface NumericVerification {
  status: NumericVerificationStatus;
  checked_count: number;
  ungrounded_numbers: string[];
  retried: boolean;
}

export interface ResponseTelemetry {
  latency_ms: number;
  input_tokens: number;
  output_tokens: number;
  cached_tokens: number;
  estimated_cost_usd: number | null;
  tool_calls_count: number;
}

export interface ChatResponse {
  session_id: string;
  answer_markdown: string;
  evidence_cards: EvidenceCard[];
  provenance: DataProvenance[];
  assumptions: string[];
  confidence: Confidence;
  suggested_followups: string[];
  llm_provider_active: string;
  llm_model_active: string;
  numeric_verification: NumericVerification;
  telemetry: ResponseTelemetry;
}

export interface HealthResponse {
  status: string;
  llm_provider_active: string;
  llm_model_active: string;
}

// --- ranking_table ---------------------------------------------------------
export interface RankedAirport {
  iata: string;
  name: string;
  state: string;
  region: string;
  hub_size: string;
  enplanements: number | null;
  aiai_score: number;
  demand_index: number;
  congestion_index: number;
  yield_potential_index: number;
  headroom_index: number;
  primary_catalyst: string;
  primary_risk: string;
  live_faa_status: string | null;
  confidence: Confidence;
}

export interface RankAirportsData {
  region_or_states: string[];
  min_enplanements: number;
  weights: Record<string, number>;
  ranked_airports: RankedAirport[];
}

// --- comparison_matrix -----------------------------------------------------
export interface ComparisonRow {
  iata: string;
  name: string;
  delayed_departures_pct: number | null;
  avg_delay_minutes: number | null;
  gdp_events_annual: number | null;
  avg_load_factor_pct: number | null;
  live_faa_status: string | null;
  aiai_score: number;
  noise_curfew_flag: number;
  slot_controlled_flag: number;
  runway_constraint_note: string | null;
}

export interface CongestionDelta {
  metric: string;
  delta: number;
  unit: string;
  higher_airport: string;
}

export interface CompareData {
  comparison_matrix: ComparisonRow[];
  congestion_delta: CongestionDelta[];
  regulatory_flags: Record<string, string[]>;
  metro_peers: string[];
}

// --- long_haul_breakdown ---------------------------------------------------
export interface TrafficBucket {
  scope: string;
  total_departures: number;
  long_haul_departures: number;
  long_haul_departures_pct: number;
  long_haul_seats_pct: number | null;
}

export interface LongHaulDestination {
  dest_iata: string;
  dest_country: string;
  distance_miles: number;
  service_class: string;
  departures_performed: number;
}

export interface LongHaulData {
  airport_code: string;
  distance_threshold_miles: number;
  traffic_scope: string;
  passenger: TrafficBucket;
  all_cargo: TrafficBucket;
  long_haul_departures_pct: number;
  long_haul_seats_pct: number | null;
  top_long_haul_destinations: LongHaulDestination[];
  cargo_distortion_warning: boolean;
}

// --- unmet_demand_proxy ----------------------------------------------------
export interface ProxyFactor {
  name: string;
  value: number;
  us_benchmark: number;
  interpretation: string;
}

export interface UnmetDemandData {
  airport_code: string;
  unmet_demand_pressure_index: number;
  bottleneck_type: "terminal" | "airspace_runway" | "regulatory" | "mixed";
  factors: ProxyFactor[];
  catchment_airports: string[];
  us_benchmarks: Record<string, number>;
}

// --- live_status -----------------------------------------------------------
export interface LiveAirportStatus {
  iata: string;
  status: string;
  delay_type: string | null;
  ground_stop: boolean;
  gdp_active: boolean;
  min_delay: string | null;
  max_delay: string | null;
  reason: string | null;
  aircraft_count: number | null;
}

export interface LiveStatusData {
  fetched_at_utc: string;
  statuses: LiveAirportStatus[];
}

// --- misc ------------------------------------------------------------------
export interface Airport {
  iata: string;
  icao: string;
  name: string;
  city: string;
  state: string;
  region: string;
  metro_basin: string | null;
  hub_size: string;
}

const BASE_URL = import.meta.env.VITE_API_BASE_URL ?? "";

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(`${BASE_URL}${path}`, {
    headers: { "Content-Type": "application/json" },
    ...init,
  });
  if (!resp.ok) {
    const detail = await resp.text();
    throw new Error(`API error ${resp.status}: ${detail}`);
  }
  return (await resp.json()) as T;
}

export function sendChat(message: string, sessionId?: string): Promise<ChatResponse> {
  return request<ChatResponse>("/api/chat", {
    method: "POST",
    body: JSON.stringify({ message, session_id: sessionId ?? null }),
  });
}

export function listAirports(): Promise<{ count: number; airports: Airport[] }> {
  return request<{ count: number; airports: Airport[] }>("/api/airports");
}

export function health(): Promise<HealthResponse> {
  return request<HealthResponse>("/api/health");
}
