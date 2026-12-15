import { ArrowRight, Users } from "lucide-react";
import { useMemo } from "react";
import { useAppData } from "../state/app-data";
import type { AudiencePerformance, WorkspaceLeadCounts } from "../types/domain";

const EMPTY_LEAD_COUNTS: WorkspaceLeadCounts = { leads: 0, shortlisted: 0, contacted: 0, dismissed: 0, all: 0 };

export function AudiencesOverviewScreen({ productId, onOpenAudience }: {
  productId?: string;
  onOpenAudience: (id: string, productId: string) => void;
}) {
  const { workspaceOverview } = useAppData();
  const rows = useMemo(() => {
    const audiences = workspaceOverview?.audiences ?? [];
    return productId ? audiences.filter((row) => row.product_id === productId) : audiences;
  }, [productId, workspaceOverview?.audiences]);
  const countsByProduct = workspaceOverview?.counts_by_product;
  const counts = productId
    ? countsByProduct && (countsByProduct[productId] ?? EMPTY_LEAD_COUNTS)
    : workspaceOverview?.counts;
  const summary = useMemo(() => summarizeAudiences(rows, counts), [counts, rows]);

  return (
    <section className="audiences-overview">
      {!workspaceOverview ? <div className="audiences-overview-empty">Loading saved searches</div> : null}
      {workspaceOverview && !rows.length ? <div className="audiences-overview-empty">
        {productId ? "No saved searches for this product yet." : "No saved searches yet."}
      </div> : null}
      {workspaceOverview && rows.length ? (
        <>
          <section className="audiences-overview-metrics" aria-label="Lead funnel">
            <OverviewMetric label="Leads" value={summary.leads ?? "–"} detail={productId ? "Unique across this product’s saved searches" : "Unique across all saved searches"} />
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
              <header><strong>Coverage by business type</strong><span>Current saved searches</span></header>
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
            <header><strong>Saved-search performance</strong><span>Select a search to inspect its leads.</span></header>
            <div className="audiences-overview-list">
              <div className="audiences-overview-columns" aria-hidden="true">
                <span>Saved search</span><span>Leads</span><span>Shortlisted</span><span>Contacted</span><span>Status</span><span />
              </div>
              {rows.map((row) => (
                <button className="audiences-overview-row" key={row.audience_id} type="button" onClick={() => onOpenAudience(row.audience_id, row.product_id)}>
                  <span className="audiences-overview-name"><Users size={16} /><span><strong>{row.label}</strong><small>{row.location_count && row.location_count > 1 ? `${row.location_count} cities` : `${row.place_label} · ${row.radius_km} km`}</small></span></span>
                  <strong>{row.lead_count}</strong>
                  <span><strong>{row.shortlisted_count}</strong><small>{formatRate(row.shortlist_rate)}</small></span>
                  <span><strong>{row.contacted_count}</strong><small>{formatRate(row.contact_rate)}</small></span>
                  <span className={`audiences-overview-state state-${row.state}`}>{stateLabel(row.state)}</span>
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

function summarizeAudiences(rows: AudiencePerformance[], counts: WorkspaceLeadCounts | undefined) {
  const { leads, shortlisted, contacted } = counts ?? {};
  const readyStates = new Set(["ready", "partial"]);
  const buildingStates = new Set(["setup", "queued", "scoring", "retrying", "waiting_validation"]);
  const byNiche = new Map<string, { audiences: number; label: string; leads: number }>();
  for (const row of rows) {
    const label = displayNicheLabel(row.niche_label || "Other");
    const current = byNiche.get(label) || { audiences: 0, label, leads: 0 };
    current.audiences += 1;
    current.leads += row.lead_count;
    byNiche.set(label, current);
  }
  const latestTimestamps = rows
    .map((row) => row.latest_run_at ? new Date(row.latest_run_at).getTime() : Number.NaN)
    .filter(Number.isFinite);
  return {
    leads,
    shortlisted,
    contacted,
    shortlistRate: leads ? (shortlisted ?? 0) / leads : 0,
    contactRate: leads ? (contacted ?? 0) / leads : 0,
    ready: rows.filter((row) => readyStates.has(row.state)).length,
    building: rows.filter((row) => buildingStates.has(row.state)).length,
    attention: rows.filter((row) => !readyStates.has(row.state) && !buildingStates.has(row.state)).length,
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
