import { useMemo, useState, type ReactNode } from "react";
import type {
  CompareData,
  ComparisonRow,
  EvidenceCard as EvidenceCardModel,
  LiveStatusData,
  LongHaulData,
  RankAirportsData,
  RankedAirport,
  UnmetDemandData,
} from "../api/client";

interface Props {
  card: EvidenceCardModel;
}

const BOTTLENECK_STYLES: Record<string, string> = {
  terminal: "bg-sky-100 text-sky-800",
  airspace_runway: "bg-amber-100 text-amber-800",
  regulatory: "bg-rose-100 text-rose-800",
  mixed: "bg-slate-100 text-slate-700",
};

function scoreColor(score: number): string {
  if (score >= 70) return "bg-emerald-500";
  if (score >= 45) return "bg-amber-500";
  return "bg-rose-500";
}

// Pressure is inverted vs. attractiveness: high pressure = high investment risk.
function pressureColor(index: number): string {
  if (index >= 85) return "bg-rose-500";
  if (index >= 70) return "bg-amber-500";
  if (index >= 40) return "bg-indigo-500";
  return "bg-emerald-500";
}

function Badge({ children, className = "" }: { children: ReactNode; className?: string }) {
  return (
    <span className={`rounded px-1.5 py-0.5 text-[10px] font-medium ${className}`}>
      {children}
    </span>
  );
}

function Bar({ value, max = 100, className = "bg-brand-500" }: { value: number; max?: number; className?: string }) {
  const pct = Math.max(0, Math.min(100, (value / max) * 100));
  return (
    <div className="h-2 w-full overflow-hidden rounded bg-slate-100">
      <div className={`h-2 rounded ${className}`} style={{ width: `${pct}%` }} />
    </div>
  );
}

// ---------------------------------------------------------------------------
// ranking_table
// ---------------------------------------------------------------------------
type SortKey = "iata" | "aiai_score" | "demand_index" | "congestion_index" | "yield_potential_index" | "headroom_index";

const WEIGHT_LABELS: Record<string, string> = {
  demand: "Demand",
  congestion: "Congestion",
  yield_potential: "Yield",
  headroom: "Headroom",
};

/** Render the active normalised AIAI weights, e.g. "Demand 30% · Congestion 30% · …". */
function formatWeights(weights: Record<string, number> | undefined): string {
  if (!weights) return "";
  return ["demand", "congestion", "yield_potential", "headroom"]
    .filter((k) => weights[k] != null)
    .map((k) => `${WEIGHT_LABELS[k] ?? k} ${Math.round(weights[k] * 100)}%`)
    .join(" · ");
}

function RankingTable({ data }: { data: RankAirportsData }) {
  const [sortKey, setSortKey] = useState<SortKey>("aiai_score");
  const [asc, setAsc] = useState(false);

  const rows = useMemo(() => {
    const copy = [...(data.ranked_airports ?? [])];
    copy.sort((a, b) => {
      const av = a[sortKey];
      const bv = b[sortKey];
      if (typeof av === "string" && typeof bv === "string") {
        return asc ? av.localeCompare(bv) : bv.localeCompare(av);
      }
      return asc ? (av as number) - (bv as number) : (bv as number) - (av as number);
    });
    return copy;
  }, [data.ranked_airports, sortKey, asc]);

  const toggle = (key: SortKey) => {
    if (key === sortKey) setAsc((v) => !v);
    else {
      setSortKey(key);
      setAsc(key === "iata");
    }
  };

  const Header = ({
    label,
    keyName,
    hint,
  }: {
    label: string;
    keyName: SortKey;
    hint?: string;
  }) => (
    <th
      className="cursor-pointer whitespace-nowrap py-1 pr-3 text-left"
      onClick={() => toggle(keyName)}
      title={hint}
    >
      <span className={hint ? "border-b border-dotted border-slate-400" : ""}>
        {label}
      </span>
      {hint ? <span className="ml-0.5 text-slate-300">?</span> : null}
      {sortKey === keyName ? (asc ? " ▲" : " ▼") : ""}
    </th>
  );

  const weightsLabel = formatWeights(data.weights);

  return (
    <div className="overflow-x-auto">
      {weightsLabel && (
        <p className="mb-2 text-[10px] font-medium uppercase tracking-wide text-slate-400">
          Weights: {weightsLabel}
        </p>
      )}
      <table className="w-full text-xs">
        <thead>
          <tr className="text-[10px] uppercase text-slate-400">
            <Header label="Airport" keyName="iata" />
            <Header
              label="AIAI"
              keyName="aiai_score"
              hint="Airport Investment Attractiveness Index (0–100): the weighted sum of the four sub-indices below."
            />
            <Header
              label="Demand"
              keyName="demand_index"
              hint="Demand scale — annual enplanements, nationally normalised. Default weight 30%."
            />
            <Header
              label="Congestion"
              keyName="congestion_index"
              hint="Congestion pressure — ½ delayed-departure share + ½ annual GDP events. Default weight 30%."
            />
            <Header
              label="Yield"
              keyName="yield_potential_index"
              hint="Yield potential — ½ average domestic fare + ½ load factor. Default weight 20%."
            />
            <Header
              label="Headroom"
              keyName="headroom_index"
              hint="Capacity headroom — ½ runway count + ½ gate count (physical growth room). Default weight 20%."
            />
            <th className="py-1 text-left">Catalyst / Risk</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((a: RankedAirport) => (
            <tr key={a.iata} className="border-t border-slate-100 align-top">
              <td className="py-1.5 pr-3">
                <div className="font-semibold text-slate-800">{a.iata}</div>
                <div className="text-[10px] text-slate-400">{a.hub_size}</div>
              </td>
              <td className="py-1.5 pr-3">
                <div className="mb-0.5 tabular-nums font-semibold text-slate-700">
                  {a.aiai_score.toFixed(1)}
                </div>
                <Bar value={a.aiai_score} className={scoreColor(a.aiai_score)} />
              </td>
              <td className="py-1.5 pr-3 tabular-nums text-slate-600">{a.demand_index.toFixed(0)}</td>
              <td className="py-1.5 pr-3 tabular-nums text-slate-600">{a.congestion_index.toFixed(0)}</td>
              <td className="py-1.5 pr-3 tabular-nums text-slate-600">{a.yield_potential_index.toFixed(0)}</td>
              <td className="py-1.5 pr-3 tabular-nums text-slate-600">{a.headroom_index.toFixed(0)}</td>
              <td className="py-1.5 pr-3">
                <div className="text-[11px] text-emerald-700">{a.primary_catalyst}</div>
                <div className="text-[11px] text-rose-600">{a.primary_risk}</div>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

// ---------------------------------------------------------------------------
// comparison_matrix
// ---------------------------------------------------------------------------
function ComparisonMatrix({ data }: { data: CompareData }) {
  const rows = data.comparison_matrix ?? [];
  const deltas = data.congestion_delta ?? [];

  const metrics: { key: keyof ComparisonRow; label: string; unit?: string }[] = [
    { key: "aiai_score", label: "AIAI score" },
    { key: "delayed_departures_pct", label: "Delayed departures", unit: "%" },
    { key: "avg_delay_minutes", label: "Avg delay (delayed flights, min)" },
    { key: "gdp_events_annual", label: "GDP events / yr" },
    { key: "avg_load_factor_pct", label: "Load factor", unit: "%" },
    { key: "live_faa_status", label: "Live FAA status" },
  ];

  return (
    <div className="space-y-3">
      <div className="overflow-x-auto">
        <table className="w-full text-xs">
          <thead>
            <tr className="text-[10px] uppercase text-slate-400">
              <th className="py-1 text-left">Metric</th>
              {rows.map((r) => (
                <th key={r.iata} className="py-1 text-left">
                  {r.iata}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {metrics.map((m) => (
              <tr key={String(m.key)} className="border-t border-slate-100">
                <td className="py-1.5 pr-3 text-slate-500">
                  {m.label}
                  {m.unit ? ` (${m.unit})` : ""}
                </td>
                {rows.map((r) => (
                  <td key={r.iata} className="py-1.5 pr-3 tabular-nums text-slate-700">
                    {r[m.key] ?? "—"}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {deltas.length > 0 && (
        <div className="flex flex-wrap gap-2">
          {deltas.map((d) => (
            <span
              key={d.metric}
              className="rounded-full bg-brand-50 px-2.5 py-1 text-[11px] font-medium text-brand-700"
            >
              Δ {d.metric}: {d.delta.toFixed(1)} {d.unit} · higher {d.higher_airport}
            </span>
          ))}
        </div>
      )}

      {rows.some((r) => r.noise_curfew_flag || r.runway_constraint_note) && (
        <div className="space-y-1">
          {rows.map((r) => {
            const hasFlags = Boolean(r.noise_curfew_flag || r.runway_constraint_note);
            return (
              <div key={r.iata} className="flex flex-wrap items-center gap-1.5">
                <span className="text-[11px] font-semibold text-slate-600">{r.iata}:</span>
                {r.noise_curfew_flag ? (
                  <Badge className="bg-rose-100 text-rose-800">⚠ noise / curfew cap</Badge>
                ) : null}
                {r.runway_constraint_note ? (
                  <Badge className="bg-amber-100 text-amber-800">⚠ runway constraint</Badge>
                ) : null}
                {!hasFlags ? (
                  <Badge className="bg-slate-100 text-slate-500">No regulatory caps</Badge>
                ) : null}
                {r.runway_constraint_note ? (
                  <span className="text-[11px] text-slate-500">{r.runway_constraint_note}</span>
                ) : null}
              </div>
            );
          })}
        </div>
      )}

      {data.metro_peers.length > 0 && (
        <p className="text-[11px] text-slate-500">
          Metro-basin peers: <span className="font-medium">{data.metro_peers.join(", ")}</span>
        </p>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// long_haul_breakdown
// ---------------------------------------------------------------------------
function LongHaulBreakdown({ data }: { data: LongHaulData }) {
  const buckets = [data.passenger, data.all_cargo];
  return (
    <div className="space-y-3">
      {data.cargo_distortion_warning && (
        <div className="rounded border border-rose-200 bg-rose-50 px-3 py-2 text-[11px] font-medium text-rose-700">
          ⚠ Cargo distortion: freight dominates long-haul departures — this is a cargo hub,
          not a passenger long-haul gateway. Passenger-terminal capex would target the wrong demand.
        </div>
      )}

      <div className="space-y-2">
        {buckets.map((b) => (
          <div key={b.scope}>
            <div className="mb-1 flex items-center justify-between text-[11px] text-slate-500">
              <span className="font-semibold uppercase">
                {b.scope === "passenger" ? "Passenger (F/L)" : "All-Cargo (G/P)"}
              </span>
              <span className="tabular-nums">
                {b.long_haul_departures_pct.toFixed(1)}% long-haul
                {b.long_haul_seats_pct != null ? ` · ${b.long_haul_seats_pct.toFixed(1)}% seats` : ""}
              </span>
            </div>
            <Bar
              value={b.long_haul_departures_pct}
              className={b.scope === "passenger" ? "bg-sky-500" : "bg-violet-500"}
            />
          </div>
        ))}
      </div>

      {data.top_long_haul_destinations.length > 0 && (
        <div>
          <p className="mb-1 text-[10px] font-semibold uppercase text-slate-400">
            Top long-haul destinations
          </p>
          <table className="w-full text-xs">
            <thead>
              <tr className="text-[10px] uppercase text-slate-400">
                <th className="py-1 text-left">Dest</th>
                <th className="py-1 text-left">Country</th>
                <th className="py-1 text-left">Miles</th>
                <th className="py-1 text-left">Class</th>
              </tr>
            </thead>
            <tbody>
              {data.top_long_haul_destinations.map((d) => (
                <tr key={`${d.dest_iata}-${d.service_class}`} className="border-t border-slate-100">
                  <td className="py-1 font-semibold text-slate-700">{d.dest_iata}</td>
                  <td className="py-1 text-slate-500">{d.dest_country}</td>
                  <td className="py-1 tabular-nums text-slate-600">{d.distance_miles.toFixed(0)}</td>
                  <td className="py-1">
                    <Badge
                      className={
                        d.service_class === "F" || d.service_class === "L"
                          ? "bg-sky-100 text-sky-800"
                          : "bg-violet-100 text-violet-800"
                      }
                    >
                      {d.service_class}
                    </Badge>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// unmet_demand_proxy
// ---------------------------------------------------------------------------
interface FactorDisplay {
  value: string;
  benchmark: string;
  note?: string;
}

/** Render each proxy factor with an explicit, human-readable unit. */
function formatFactor(name: string, value: number, benchmark: number): FactorDisplay {
  switch (name) {
    case "seat_saturation":
      return { value: `${value.toFixed(1)}%`, benchmark: `US ${benchmark.toFixed(1)}%` };
    case "fare_premium":
      return { value: `$${value.toFixed(0)}`, benchmark: `US $${benchmark.toFixed(0)}` };
    case "operational_bottleneck":
      return {
        value: `${value.toFixed(0)} pts`,
        benchmark: `US ${benchmark.toFixed(1)} pts`,
        note: "composite of annual GDP events + delay rate",
      };
    case "catchment_spillover":
      return {
        value: `${(value * 100).toFixed(1)}% of basin traffic`,
        benchmark: `US ${(benchmark * 100).toFixed(0)}%`,
      };
    default:
      return { value: String(value), benchmark: `US ${benchmark}` };
  }
}

function UnmetDemandProxy({ data }: { data: UnmetDemandData }) {
  return (
    <div className="space-y-3">
      <div>
        <div className="mb-1 flex items-center justify-between text-[11px]">
          <span className="font-semibold uppercase text-slate-500">Pressure Index (0–100)</span>
          <span className="flex items-center gap-2">
            <Badge className={BOTTLENECK_STYLES[data.bottleneck_type] ?? "bg-slate-100 text-slate-700"}>
              {data.bottleneck_type.replace("_", " / ")}
            </Badge>
            <span className="tabular-nums font-semibold text-slate-700">
              {data.unmet_demand_pressure_index.toFixed(1)}
            </span>
          </span>
        </div>
        <Bar value={data.unmet_demand_pressure_index} className={pressureColor(data.unmet_demand_pressure_index)} />
      </div>

      <div className="grid grid-cols-2 gap-2">
        {data.factors.map((f) => {
          const fmt = formatFactor(f.name, f.value, f.us_benchmark);
          return (
            <div key={f.name} className="rounded border border-slate-200 bg-slate-50 p-2">
              <div className="text-[10px] font-semibold uppercase text-slate-400">
                {f.name.replace(/_/g, " ")}
              </div>
              <div className="text-sm tabular-nums font-semibold text-slate-700">
                {fmt.value}
                <span className="ml-1 text-[10px] font-normal text-slate-400">
                  vs {fmt.benchmark}
                </span>
              </div>
              {fmt.note && (
                <div className="text-[9px] leading-tight text-slate-400">{fmt.note}</div>
              )}
              <div className="mt-0.5 text-[10px] leading-tight text-slate-500">{f.interpretation}</div>
            </div>
          );
        })}
      </div>

      {data.catchment_airports.length > 0 && (
        <div className="flex items-center gap-2">
          <span className="text-[11px] font-semibold uppercase text-slate-400">Spillover peers:</span>
          {data.catchment_airports.map((c) => (
            <Badge key={c} className="bg-brand-100 text-brand-700">
              {c}
            </Badge>
          ))}
        </div>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// live_status
// ---------------------------------------------------------------------------
function LiveStatus({ data }: { data: LiveStatusData }) {
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap gap-2">
        {data.statuses.map((s) => {
          const abnormal = s.ground_stop || s.gdp_active || (s.status && s.status !== "Normal Operations");
          return (
            <span
              key={s.iata}
              className={`rounded-full px-2.5 py-1 text-[11px] font-medium ${
                abnormal ? "bg-amber-100 text-amber-800" : "bg-emerald-100 text-emerald-800"
              }`}
              title={s.reason ?? undefined}
            >
              {s.iata}: {s.status}
              {s.aircraft_count != null ? ` · ${s.aircraft_count} ac` : ""}
            </span>
          );
        })}
      </div>
      <p className="text-[10px] text-slate-400">fetched_at_utc: {data.fetched_at_utc}</p>
    </div>
  );
}

// ---------------------------------------------------------------------------
// dispatcher
// ---------------------------------------------------------------------------
export default function EvidenceCard({ card }: Props) {
  return (
    <div className="rounded-lg border border-slate-200 bg-white p-3 shadow-sm">
      <div className="mb-2 flex items-center justify-between">
        <span className="text-xs font-semibold uppercase tracking-wide text-brand-600">
          {card.title}
        </span>
        <Badge className="bg-slate-100 text-slate-500">{card.card_type}</Badge>
      </div>

      {card.card_type === "ranking_table" && (
        <RankingTable data={card.data as unknown as RankAirportsData} />
      )}
      {card.card_type === "comparison_matrix" && (
        <ComparisonMatrix data={card.data as unknown as CompareData} />
      )}
      {card.card_type === "long_haul_breakdown" && (
        <LongHaulBreakdown data={card.data as unknown as LongHaulData} />
      )}
      {card.card_type === "unmet_demand_proxy" && (
        <UnmetDemandProxy data={card.data as unknown as UnmetDemandData} />
      )}
      {card.card_type === "live_status" && (
        <LiveStatus data={card.data as unknown as LiveStatusData} />
      )}
    </div>
  );
}
