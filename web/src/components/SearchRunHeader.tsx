import { LoaderCircle, Square } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import type { DiscoveryRun, Territory } from "../types/domain";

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

export function savedSearchPlaces(profile: Territory) {
  return profile.locations?.length
    ? profile.locations.map((location) => location.label.split(",")[0]).join(", ")
    : (profile.place_label || profile.city || "").split(",")[0];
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
    return { title: "This search couldn’t finish.", body: run.failure_reason || "The sources didn’t respond. Use Run again in the search’s menu to try again." };
  }
  if (state === "stopped") return { title: "This search was stopped.", body: "Use Run again in the search’s menu to pick up where it left off." };
  if (state === "no_matches") {
    return { title: "No businesses matched.", body: "Use “Use these settings” in the search’s menu to try more places, another audience, or fewer “Must have” filters." };
  }
  return { title: "All of this search’s leads were dismissed.", body: "Show them below to restore any you want to keep." };
}

/** The top of a Find leads run's page: one quiet line saying what ran and how far it got.
 * Renaming and running again live in the search's menu in the sidebar. */
export function SearchRunHeader({
  onMatchedChange, onPoll, onStop, run,
}: {
  /** Called when the run reports more matches, so the list can load them. */
  onMatchedChange: () => void;
  /** Refreshes the run while it is still searching. */
  onPoll: () => Promise<void>;
  onStop: () => Promise<void>;
  run: DiscoveryRun;
}) {
  const { matched, found, label, tone, state } = specRunState(run);
  const [stopping, setStopping] = useState(false);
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
  const stop = async () => {
    setStopping(true);
    try { await onStop(); } finally { setStopping(false); }
  };

  return <header className="search-run-header" aria-live="polite">
    <div className="search-run-title">
      <h1 title={searchTitle(run)}>{searchTitle(run)}</h1>
      <p>
        <span className={`search-run-status is-${tone}`}>
          {running ? <LoaderCircle size={12} className="sl-spin-icon" aria-hidden="true" />
            : <span className={`spec-run-dot is-${tone}`} aria-hidden="true" />}
          {label}
        </span>
        <span>{running ? `${matched} leads · ${found} found so far` : `${matched} leads from ${found} found`}</span>
        {places.length ? <span title={places.join(", ")}>{places.join(", ")}</span> : null}
        <span>{when}</span>
      </p>
      {running ? <button type="button" className="secondary search-run-stop" disabled={stopping} onClick={() => void stop()}>
        <Square size={11} />{stopping ? "Stopping…" : "Stop"}</button> : null}
    </div>
  </header>;
}

/** The same one-line header for a saved search: its name, places, leads and last run. */
export function SavedSearchHeader({ leads, profile }: { leads: number; profile: Territory }) {
  const places = savedSearchPlaces(profile);
  const when = new Date(profile.last_run_at || profile.created_at).toLocaleString(undefined, {
    month: "short", day: "numeric", hour: "numeric", minute: "2-digit",
  });
  return <header className="search-run-header">
    <div className="search-run-title">
      <h1 title={profile.label}>{profile.label}</h1>
      <p>
        <span className="search-run-status is-done">
          <span className={`spec-run-dot ${profile.status === "archived" ? "is-empty" : "is-done"}`} aria-hidden="true" />
          {profile.status === "archived" ? "Archived" : "Finished"}
        </span>
        <span>{leads} {leads === 1 ? "lead" : "leads"}</span>
        {places ? <span title={places}>{places}</span> : null}
        <span>{when}</span>
      </p>
    </div>
  </header>;
}
