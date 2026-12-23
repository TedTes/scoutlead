import { LoaderCircle, Pencil, RotateCcw, Square } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import type { DiscoveryRun, WorkspaceLeadCounts } from "../types/domain";

const RUN_STATE: Record<string, { label: string; tone: string }> = {
  running: { label: "Searching", tone: "running" },
  completed: { label: "Finished", tone: "done" },
  no_matches: { label: "No matches", tone: "empty" },
  failed: { label: "Failed", tone: "failed" },
  stopped: { label: "Stopped", tone: "empty" },
};

type RunProgress = { stage?: string; found?: number; checked?: number; matched?: number };

/** A run shows the name of the search it belongs to; re-runs share it. */
export function searchTitle(run: DiscoveryRun) {
  const name = run.source_inputs?.search_name;
  return (typeof name === "string" && name) || run.name || "Search";
}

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

/** What a run's empty lead list should say, by how the run went. */
export function runEmptyCopy(run: DiscoveryRun, view: "all" | "dismissed") {
  if (view === "dismissed") return { title: "No dismissed leads.", body: "Leads you dismiss from this search show up here." };
  const { state } = specRunState(run);
  const where = runPlaces(run).join(", ");
  if (state === "running") {
    return { title: `Searching${where ? ` ${where}` : ""}…`, body: "Leads appear here as they’re found." };
  }
  if (state === "failed") {
    return { title: "This search couldn’t finish.", body: run.failure_reason || "The sources didn’t respond. Use run again (↻) to try again." };
  }
  if (state === "stopped") return { title: "This search was stopped.", body: "Use run again (↻) to pick up where it left off." };
  if (state === "no_matches") {
    return { title: "No businesses matched.", body: "Use run again (↻) to try more places, another audience, or fewer “Must have” filters." };
  }
  return { title: "All of this search’s leads were dismissed.", body: "Show them below to restore any you want to keep." };
}

/** The top of a Find leads run's page: what ran, how far it got, and its leads by stage. */
export function SearchRunHeader({
  counts, onEditAndRun, onMatchedChange, onPoll, onRename, onStop, run,
}: {
  counts?: WorkspaceLeadCounts;
  onEditAndRun: () => Promise<void>;
  /** Called when the run reports more matches, so the list can load them. */
  onMatchedChange: () => void;
  /** Refreshes the run while it is still searching. */
  onPoll: () => Promise<void>;
  onRename: () => void;
  onStop: () => Promise<void>;
  run: DiscoveryRun;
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
        <h1 title={searchTitle(run)}>{searchTitle(run)}</h1>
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
          aria-label="Edit and run again" title="Edit and run again"
          onClick={() => void act("edit", onEditAndRun)}>
          {busy === "edit" ? <LoaderCircle size={13} className="sl-spin-icon" /> : <RotateCcw size={13} />}</button>
        <button type="button" className="secondary" aria-label="Rename search" title="Rename" onClick={onRename}>
          <Pencil size={13} /></button>
      </div>
    </div>
    {counts && (counts.leads + counts.shortlisted + counts.contacted) ? <p className="search-run-summary">
      {[
        `${counts.leads} to review`,
        counts.shortlisted ? `${counts.shortlisted} shortlisted` : "",
        counts.contacted ? `${counts.contacted} contacted` : "",
      ].filter(Boolean).join(" · ")}
      {counts.leads ? <span> — shortlist the ones worth contacting</span> : null}
    </p> : null}
  </header>;
}
