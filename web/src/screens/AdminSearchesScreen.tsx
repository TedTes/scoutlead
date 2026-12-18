import { RefreshCw } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import type { ApiClient } from "../api/client";
import type { AdminSearchRun } from "../types/domain";
import { ago } from "./AdminSourcesScreen";
import "./AdminHealth.css";

const STATUS: Record<AdminSearchRun["status"], { label: string; tone: "good" | "warn" | "bad" | "muted" }> = {
  running: { label: "Running", tone: "muted" },
  completed: { label: "Found leads", tone: "good" },
  no_matches: { label: "No matches", tone: "warn" },
  failed: { label: "Failed", tone: "bad" },
  stopped: { label: "Stopped", tone: "muted" },
};

/** Every lead search across workspaces, newest first, with how each source did. */
export function AdminSearchesScreen({ api }: { api: ApiClient }) {
  const [searches, setSearches] = useState<AdminSearchRun[] | null>(null);
  const [onlyProblems, setOnlyProblems] = useState(false);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      setSearches(await api.getAdminSearches());
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Searches could not be loaded.");
    } finally {
      setLoading(false);
    }
  }, [api]);

  useEffect(() => { void load(); }, [load]);

  const problem = (search: AdminSearchRun) =>
    Boolean(search.problem) || ["failed", "no_matches"].includes(search.status)
    || search.sources.some((source) => source.failed > 0);
  const shown = (searches ?? []).filter((search) => !onlyProblems || problem(search));
  const failing = (searches ?? []).filter(problem).length;

  return (
    <section className="admin-health">
      <header className="admin-health-header">
        <div>
          <h1>Searches</h1>
          <p>{searches ? `${searches.length} recent searches · ${failing} with problems` : "Lead searches people ran, across every workspace."}</p>
        </div>
        <div className="admin-header-actions">
          <label className="admin-health-toggle">
            <input checked={onlyProblems} type="checkbox" onChange={(event) => setOnlyProblems(event.target.checked)} />
            Only problems
          </label>
          <button className="admin-icon-button" disabled={loading} title="Refresh" type="button" onClick={() => void load()}>
            <RefreshCw size={14} />
          </button>
        </div>
      </header>
      {error ? <div className="admin-error" role="alert">{error}</div> : null}
      {!searches && !error ? <p className="admin-health-empty" role="status">Loading searches…</p> : null}
      {searches && !shown.length ? <p className="admin-health-empty">{onlyProblems ? "No searches with problems." : "No searches yet."}</p> : null}
      {shown.length ? (
        <div className="admin-search-table-wrap">
          <table className="admin-search-table">
            <thead>
              <tr><th>Search</th><th>Status</th><th>Leads</th><th>Sources</th><th>Started</th></tr>
            </thead>
            <tbody>
              {shown.map((search) => {
                const status = STATUS[search.status];
                return (
                  <tr key={search.id}>
                    <td>
                      <strong title={search.name}>{search.name}</strong>
                      <span>{search.product}{search.workspace ? ` · ${search.workspace}` : ""}{search.places.length ? ` · ${search.places.join(", ")}` : ""}</span>
                      {search.problem ? <em>{search.problem}</em> : null}
                    </td>
                    <td><span className={`admin-health-pill is-${status.tone}`}>{status.label}</span></td>
                    <td className="admin-search-counts">
                      <strong>{search.matched} / {search.limit}</strong>
                      <span>
                        {search.found} found{search.reused ? ` (${search.reused} reused)` : ""} · {search.checked} checked
                        {search.already_seen ? ` · ${search.already_seen} seen before` : ""}
                      </span>
                    </td>
                    <td>
                      <div className="admin-search-sources">
                        {search.sources.length ? search.sources.map((source) => (
                          <span
                            className={`admin-health-pill is-${source.failed ? (source.ok ? "warn" : "bad") : "good"}`}
                            key={source.id}
                            title={source.problem ?? `${source.ok} ok`}
                          >
                            {source.id.replace(/_/g, " ")}{source.failed ? ` · ${source.problem ?? "failed"}` : ""}
                          </span>
                        )) : <span className="admin-health-muted">No source calls</span>}
                      </div>
                    </td>
                    <td className="admin-health-muted" title={new Date(search.created_at).toLocaleString()}>{ago(search.created_at)}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      ) : null}
    </section>
  );
}
