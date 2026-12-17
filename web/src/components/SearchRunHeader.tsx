import { LoaderCircle, Pencil, RotateCcw, Square } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import type { DiscoveryRun, WorkspaceLeadCounts } from "../types/domain";
import type { LeadWorkflowView } from "../types/navigation";

const RUN_STATE: Record<string, { label: string; tone: string }> = {
  running: { label: "Searching", tone: "running" },
  completed: { label: "Finished", tone: "done" },
  no_matches: { label: "No matches", tone: "empty" },
  failed: { label: "Failed", tone: "failed" },
  stopped: { label: "Stopped", tone: "empty" },
};

type RunProgress = { stage?: string; found?: number; checked?: number; matched?: number };

export function specRunState(run: DiscoveryRun) {
  const progress = (run.source_inputs?.buyer_progress ?? {}) as RunProgress;
  const matched = Number(progress.matched ?? 0);
  const state = run.status === "completed" ? (matched ? "completed" : "no_matches")
    : run.status === "failed" ? "failed" : run.status === "paused" ? "stopped" : "running";
  return {
    matched, found: Number(progress.found ?? 0), checked: Number(progress.checked ?? 0),
    ...RUN_STATE[state], state,
  };
}

export function runPlaces(run: DiscoveryRun) {
  return Array.isArray(run.source_inputs?.search_places)
    ? (run.source_inputs.search_places as string[]).map((place) => place.split(",")[0]) : [];
}

const VIEWS: Array<{ id: LeadWorkflowView; label: string; count: keyof WorkspaceLeadCounts }> = [
  { id: "inbox", label: "Leads", count: "leads" },
  { id: "shortlisted", label: "Shortlisted", count: "shortlisted" },
  { id: "contacted", label: "Contacted", count: "contacted" },
  { id: "dismissed", label: "Dismissed", count: "dismissed" },
];

/** The top of a Find leads run's page: what ran, how far it got, and its leads by stage. */
export function SearchRunHeader({
  counts, onEditAndRun, onMatchedChange, onPoll, onRename, onStop, onViewChange, run, view,
}: {
  counts?: WorkspaceLeadCounts;
  onEditAndRun: () => Promise<void>;
  /** Called when the run reports more matches, so the list can load them. */
  onMatchedChange: () => void;
  /** Refreshes the run while it is still searching. */
  onPoll: () => Promise<void>;
  onRename: () => void;
  onStop: () => Promise<void>;
  onViewChange: (view: LeadWorkflowView) => void;
  run: DiscoveryRun;
  view: LeadWorkflowView;
}) {
  const { matched, found, label, tone, state } = specRunState(run);
  const [busy, setBusy] = useState<"" | "edit" | "stop">("");
  const running = state === "running";

  useEffect(() => {
    if (!running) return;
    const timer = window.setInterval(() => void onPoll().catch(() => {}), 3000);
    return () => window.clearInterval(timer);
  }, [running, onPoll]);

  const seenMatched = useRef(matched);
  useEffect(() => {
    if (matched === seenMatched.current) return;
    seenMatched.current = matched;
    onMatchedChange();
  }, [matched, onMatchedChange]);

  const places = runPlaces(run);
  const when = new Date(run.created_at).toLocaleString(undefined, {
    month: "short", day: "numeric", hour: "numeric", minute: "2-digit",
  });
  const act = async (kind: "edit" | "stop", action: () => Promise<void>) => {
    setBusy(kind);
    try { await action(); } finally { setBusy(""); }
  };

  return <header className="search-run-header" aria-live="polite">
    <div className="search-run-title">
      <div>
        <h1 title={run.name || "Search"}>{run.name || "Search"}</h1>
        <p>
          <span className={`search-run-status is-${tone}`}>
            {running ? <LoaderCircle size={13} className="sl-spin-icon" aria-hidden="true" />
              : <span className={`spec-run-dot is-${tone}`} aria-hidden="true" />}
            {label}
          </span>
          <span>{running ? `${matched} matched · ${found} found so far` : `${matched} matched of ${found} found`}</span>
          {places.length ? <span title={places.join(", ")}>{places.join(", ")}</span> : null}
          <span>{when}</span>
        </p>
      </div>
      <div className="search-run-actions">
        {running ? <button type="button" className="secondary" disabled={Boolean(busy)}
          onClick={() => void act("stop", onStop)}><Square size={13} />{busy === "stop" ? "Stopping…" : "Stop"}</button> : null}
        <button type="button" className="secondary" disabled={Boolean(busy)}
          onClick={() => void act("edit", onEditAndRun)}>
          <RotateCcw size={13} />{busy === "edit" ? "Loading…" : "Edit & run again"}</button>
        <button type="button" className="secondary" aria-label="Rename search" title="Rename" onClick={onRename}>
          <Pencil size={13} /></button>
      </div>
    </div>
    {state === "no_matches" ? <p className="search-run-note">No businesses matched. Use “Edit & run again” to try
      more places, another audience, or fewer “Must have” signals.</p> : null}
    {state === "failed" ? <p className="search-run-note">The sources couldn’t finish this search.
      {run.failure_reason ? ` ${run.failure_reason}` : ""}</p> : null}
    <nav className="search-run-views" aria-label="Leads from this search">
      {VIEWS.map((item) => <button key={item.id} type="button" aria-pressed={view === item.id}
        className={view === item.id ? "active" : ""} onClick={() => onViewChange(item.id)}>
        {item.label}<em>{counts ? counts[item.count] : "–"}</em>
      </button>)}
    </nav>
  </header>;
}
