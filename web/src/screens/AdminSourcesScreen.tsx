import { ExternalLink, RefreshCw } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import type { ApiClient } from "../api/client";
import type { AdminSource, AdminSourceHealth } from "../types/domain";
import "./AdminHealth.css";

const TONE: Record<AdminSource["status"], "good" | "warn" | "bad" | "muted"> = {
  working: "good",
  idle: "muted",
  not_set_up: "muted",
  cap: "warn",
  rate_limited: "warn",
  provider_down: "warn",
  out_of_credits: "bad",
  bad_key: "bad",
  not_configured: "bad",
  failing: "bad",
};

export function ago(value: string | null) {
  if (!value) return "—";
  const minutes = Math.round((Date.now() - new Date(value).getTime()) / 60000);
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${minutes} min ago`;
  const hours = Math.round(minutes / 60);
  if (hours < 48) return `${hours} h ago`;
  return `${Math.round(hours / 24)} days ago`;
}

/** Is each lead source working, and if not, what to do about it. */
export function AdminSourcesScreen({ api }: { api: ApiClient }) {
  const [health, setHealth] = useState<AdminSourceHealth | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      setHealth(await api.getAdminSources());
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Sources could not be loaded.");
    } finally {
      setLoading(false);
    }
  }, [api]);

  useEffect(() => { void load(); }, [load]);

  const sources = health?.sources ?? [];
  const problems = sources.filter((source) => ["bad", "warn"].includes(TONE[source.status])).length;

  return (
    <section className="admin-health">
      <header className="admin-health-header">
        <div>
          <h1>Sources</h1>
          <p>
            {health ? (problems ? `${problems} source${problems === 1 ? " needs" : "s need"} attention` : "All connected sources are working")
              : "Where leads come from, and whether each source is answering."}
          </p>
        </div>
        <button className="admin-icon-button" disabled={loading} title="Refresh" type="button" onClick={() => void load()}>
          <RefreshCw size={14} />
        </button>
      </header>
      {error ? <div className="admin-error" role="alert">{error}</div> : null}
      {!health && !error ? <p className="admin-health-empty" role="status">Loading sources…</p> : null}
      <div className="admin-source-list">
        {sources.map((source) => <SourceCard key={source.id} source={source} />)}
      </div>
      {health ? (
        <p className="admin-health-footnote">
          Counts cover the last 7 days. “Searches” are lead searches people ran; “background” is the automatic index
          refresh, which is off unless BUSINESS_INDEX_SCHEDULER_ENABLED is set.
        </p>
      ) : null}
    </section>
  );
}

function SourceCard({ source }: { source: AdminSource }) {
  const tone = TONE[source.status];
  const usage = source.usage;
  const week = source.last_week;
  return (
    <article className={`admin-source-card is-${tone}`}>
      <header>
        <div>
          <strong>{source.label}</strong>
          {source.detail ? <span>{source.detail}</span> : null}
        </div>
        <span className={`admin-health-pill is-${tone}`}>{source.status_label}</span>
      </header>
      {source.advice ? <p className="admin-source-advice">{source.advice}</p> : null}
      {source.enabled ? (
        <dl className="admin-source-facts">
          <div><dt>Last worked</dt><dd>{ago(source.last_success_at)}</dd></div>
          <div><dt>Last failed</dt><dd>{ago(source.last_failure_at)}</dd></div>
          <div><dt>Searches</dt><dd>{week.searches.ok} ok · {week.searches.failed} failed</dd></div>
          <div><dt>Background</dt><dd>{week.background.ok} ok · {week.background.failed} failed</dd></div>
        </dl>
      ) : null}
      {usage ? (
        <div className="admin-source-usage">
          <Meter label="Today" used={usage.used_today} limit={usage.daily_limit} />
          <Meter label="This month" used={usage.used_month} limit={usage.monthly_limit} />
          <small>
            ScoutLead’s own cap, spread evenly over the month. Resets {new Date(usage.resets_at).toLocaleString()}.
            Change it with GOOGLE_PLACES_MONTHLY_REQUEST_LIMIT on the API and worker.
          </small>
        </div>
      ) : null}
      {source.last_error ? <p className="admin-source-error" title={source.last_error}>{source.last_error}</p> : null}
      {source.billing ? (
        <a className="admin-source-link" href={source.billing.url} rel="noreferrer" target="_blank">
          {source.billing.label} <ExternalLink size={12} />
        </a>
      ) : null}
    </article>
  );
}

function Meter({ label, used, limit }: { label: string; used: number; limit: number }) {
  const share = limit ? Math.min(1, used / limit) : 1;
  return (
    <div className="admin-meter">
      <span>{label}</span>
      <div className="admin-meter-track"><div className={share >= 1 ? "is-full" : ""} style={{ width: `${share * 100}%` }} /></div>
      <strong>{used.toLocaleString()} / {limit.toLocaleString()}</strong>
    </div>
  );
}
