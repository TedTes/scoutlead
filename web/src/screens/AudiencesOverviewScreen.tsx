import { ArrowRight, Search, Users } from "lucide-react";
import { useMemo } from "react";
import { useAppData } from "../state/app-data";
import type { AudiencePerformance, RunPerformance, WorkspaceLeadCounts } from "../types/domain";

const EMPTY_LEAD_COUNTS: WorkspaceLeadCounts = { leads: 0, shortlisted: 0, contacted: 0, dismissed: 0, all: 0 };

type Readiness = "ready" | "building" | "attention";

/** One row of the overview: an older saved search or a Find leads run. */
type OverviewRow = {
  key: string;
  kind: "audience" | "run";
  id: string;
  productId: string;
  label: string;
  detail: string;
  group: string;
  readiness: Readiness;
  state: string;
  stateLabel: string;
  leads: number;
  shortlisted: number;
  contacted: number;
  shortlistRate: number;
  contactRate: number;
  latestRunAt?: string | null;
};

const READY_STATES = new Set(["ready", "partial"]);
const BUILDING_STATES = new Set(["setup", "queued", "scoring", "retrying", "waiting_validation"]);
const RUN_STATE: Record<RunPerformance["state"], { readiness: Readiness; label: string; css: string }> = {
  completed: { readiness: "ready", label: "Finished", css: "ready" },
  no_matches: { readiness: "ready", label: "No matches", css: "no_matches" },
  stopped: { readiness: "ready", label: "Stopped", css: "no_matches" },
  running: { readiness: "building", label: "Searching", css: "waiting_validation" },
  failed: { readiness: "attention", label: "Needs attention", css: "failed" },
};

function audienceRow(row: AudiencePerformance): OverviewRow {
  return {
    key: `audience:${row.audience_id}`, kind: "audience", id: row.audience_id, productId: row.product_id,
    label: row.label,
    detail: row.location_count && row.location_count > 1 ? `${row.location_count} cities` : `${row.place_label} · ${row.radius_km} km`,
    group: displayNicheLabel(row.niche_label || "Other"),
    readiness: READY_STATES.has(row.state) ? "ready" : BUILDING_STATES.has(row.state) ? "building" : "attention",
    state: row.state, stateLabel: stateLabel(row.state),
    leads: row.lead_count, shortlisted: row.shortlisted_count, contacted: row.contacted_count,
    shortlistRate: row.shortlist_rate, contactRate: row.contact_rate, latestRunAt: row.latest_run_at,
  };
}

function runRow(row: RunPerformance): OverviewRow {
  const state = RUN_STATE[row.state] ?? RUN_STATE.running;
  const places = row.places.map((place) => place.split(",")[0]);
  return {
    key: `run:${row.run_id}`, kind: "run", id: row.run_id, productId: row.product_id,
    label: row.label,
    detail: places.length > 2 ? `${places.length} cities` : places.join(", ") || "Find leads search",
    group: row.group_label, readiness: state.readiness, state: state.css, stateLabel: state.label,
    leads: row.lead_count, shortlisted: row.shortlisted_count, contacted: row.contacted_count,
    shortlistRate: row.shortlist_rate, contactRate: row.contact_rate, latestRunAt: row.latest_run_at,
  };
}

export function AudiencesOverviewScreen({ productId, onOpenAudience, onOpenRun }: {
  productId?: string;
  onOpenAudience: (id: string, productId: string) => void;
  onOpenRun?: (runId: string, productId: string) => void;
}) {
  const { workspaceOverview } = useAppData();
  const rows = useMemo(() => {
    const all = [
      ...(workspaceOverview?.runs ?? []).map(runRow),
      ...(workspaceOverview?.audiences ?? []).map(audienceRow),
    ].filter((row) => !productId || row.productId === productId);
    const time = (row: OverviewRow) => (row.latestRunAt ? Date.parse(row.latestRunAt) : 0) || 0;
    return all.sort((left, right) => time(right) - time(left));
  }, [productId, workspaceOverview?.audiences, workspaceOverview?.runs]);
  const countsByProduct = workspaceOverview?.counts_by_product;
  const counts = productId
    ? countsByProduct && (countsByProduct[productId] ?? EMPTY_LEAD_COUNTS)
    : workspaceOverview?.counts;
  const summary = useMemo(() => summarizeAudiences(rows, counts), [counts, rows]);

  return (
    <section className="audiences-overview">
      {!workspaceOverview ? <div className="audiences-overview-empty">Loading saved searches</div> : null}
      {workspaceOverview && !rows.length ? <div className="audiences-overview-empty">
        {productId ? "No searches for this product yet. Use Find leads to run one." : "No searches yet."}
      </div> : null}
      {workspaceOverview && rows.length ? (
        <>
          <section className="audiences-overview-metrics" aria-label="Lead funnel">
            <OverviewMetric label="Leads" value={summary.leads ?? "–"} detail={productId ? "Unique across this product’s searches" : "Unique across all searches"} />
            <OverviewMetric label="Shortlisted" value={summary.shortlisted ?? "–"} detail={counts ? formatRate(summary.shortlistRate) : "–"} />
            <OverviewMetric label="Contacted" value={summary.contacted ?? "–"} detail={counts ? formatRate(summary.contactRate) : "–"} />
            <OverviewMetric label="Ready searches" value={`${summary.ready} / ${rows.length}`} detail={summary.latestRun ? `Latest collection ${formatRecency(summary.latestRun)}` : "No collection yet"} />
          </section>

          <section className="audiences-overview-breakdown" aria-label="Saved search readiness and coverage">
            <div className="audiences-overview-panel">
              <header><strong>Search readiness</strong><span>Where collection stands</span></header>
              <div className="overview-status-list">
                <OverviewStatus label="Ready" value={summary.ready} tone="green" />
                <OverviewStatus label="Building or validating" value={summary.building} tone="amber" />
                <OverviewStatus label="Needs attention" value={summary.attention} tone="red" />
              </div>
            </div>
            <div className="audiences-overview-panel">
              <header><strong>Coverage by business type</strong><span>Current searches</span></header>
              <div className="overview-coverage-list">
                {summary.byNiche.slice(0, 5).map((item) => (
                  <div key={item.label}>
                    <span><strong>{item.label}</strong><small>{item.audiences} {item.audiences === 1 ? "search" : "searches"}</small></span>
                    <em>{item.leads} leads</em>
                  </div>
                ))}
              </div>
            </div>
          </section>

          <section className="audiences-overview-table-section">
            <header><strong>Search performance</strong><span>Select a search to inspect its leads.</span></header>
            <div className="audiences-overview-list">
              <div className="audiences-overview-columns" aria-hidden="true">
                <span>Search</span><span>Leads</span><span>Shortlisted</span><span>Contacted</span><span>Status</span><span />
              </div>
              {rows.map((row) => (
                <button className="audiences-overview-row" key={row.key} type="button"
                  onClick={() => row.kind === "run" ? onOpenRun?.(row.id, row.productId) : onOpenAudience(row.id, row.productId)}>
                  <span className="audiences-overview-name">{row.kind === "run" ? <Search size={16} /> : <Users size={16} />}<span><strong>{row.label}</strong><small>{row.detail}</small></span></span>
                  <strong>{row.leads}</strong>
                  <span><strong>{row.shortlisted}</strong><small>{formatRate(row.shortlistRate)}</small></span>
                  <span><strong>{row.contacted}</strong><small>{formatRate(row.contactRate)}</small></span>
                  <span className={`audiences-overview-state state-${row.state}`}>{row.stateLabel}</span>
                  <ArrowRight size={15} />
                </button>
              ))}
            </div>
          </section>
        </>
      ) : null}
    </section>
  );
}

function OverviewMetric({ detail, label, value }: { detail: string; label: string; value: number | string }) {
  return <article><span>{label}</span><strong>{value}</strong><small>{detail}</small></article>;
}

function OverviewStatus({ label, tone, value }: { label: string; tone: "green" | "amber" | "red"; value: number }) {
  return <div><span><i className={`overview-status-dot ${tone}`} />{label}</span><strong>{value}</strong></div>;
}

function summarizeAudiences(rows: OverviewRow[], counts: WorkspaceLeadCounts | undefined) {
  const { leads, shortlisted, contacted } = counts ?? {};
  const byNiche = new Map<string, { audiences: number; label: string; leads: number }>();
  for (const row of rows) {
    const current = byNiche.get(row.group) || { audiences: 0, label: row.group, leads: 0 };
    current.audiences += 1;
    current.leads += row.leads;
    byNiche.set(row.group, current);
  }
  const latestTimestamps = rows
    .map((row) => row.latestRunAt ? new Date(row.latestRunAt).getTime() : Number.NaN)
    .filter(Number.isFinite);
  return {
    leads,
    shortlisted,
    contacted,
    shortlistRate: leads ? (shortlisted ?? 0) / leads : 0,
    contactRate: leads ? (contacted ?? 0) / leads : 0,
    ready: rows.filter((row) => row.readiness === "ready").length,
    building: rows.filter((row) => row.readiness === "building").length,
    attention: rows.filter((row) => row.readiness === "attention").length,
    latestRun: latestTimestamps.length ? new Date(Math.max(...latestTimestamps)).toISOString() : "",
    byNiche: [...byNiche.values()].sort((a, b) => b.leads - a.leads || b.audiences - a.audiences),
  };
}

function displayNicheLabel(value: string) {
  return value
    .replace(/^home[ -]services?\s+/i, "")
    .replace(/\s+(businesses|companies|contractors|services)$/i, "")
    .replace(/\bhvac\b/gi, "HVAC")
    .trim() || value;
}

function formatRate(value: number) {
  return `${Math.round(value * 100)}% of leads`;
}

function formatRecency(value: string) {
  const elapsed = Date.now() - new Date(value).getTime();
  if (!Number.isFinite(elapsed) || elapsed < 0) return "recently";
  const hours = Math.floor(elapsed / 3_600_000);
  if (hours < 1) return "less than an hour ago";
  if (hours < 24) return `${hours}h ago`;
  const days = Math.floor(hours / 24);
  return `${days}d ago`;
}

function stateLabel(value: string) {
  if (value === "waiting_validation") return "Validating";
  if (value === "ready" || value === "partial") return "Ready";
  if (value === "failed") return "Needs attention";
  return value.replace(/_/g, " ");
}
