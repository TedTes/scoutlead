import { ArrowRight, ArrowUp, LoaderCircle, Plus, RefreshCw, X } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useAppData } from "../state/app-data";
import type {
  LocationCity, LocationRegion, SearchSpec, SearchSpecView, SpecAudience,
  SpecChannel, SpecIssue, SpecPlace, SpecSignal, SpecSignalMode,
} from "../types/domain";

const COUNTRIES = [{ code: "CA", name: "Canada" }, { code: "US", name: "United States" }] as const;
const CHANNEL_LABEL: Record<SpecChannel, string> = {
  local: "Local listings",
  web: "Web search",
  other: "Needs another source",
};
const REACH_LABEL = { good: "Findable", weak: "Partly findable", none: "No connected source" } as const;
const MAX_PLACES = 5;

function issuesFor(issues: SpecIssue[], field: SpecIssue["field"], targetId?: string) {
  return issues.filter((issue) => issue.field === field && (targetId === undefined
    ? !issue.target_id : issue.target_id === targetId));
}

function IssueList({ issues }: { issues: SpecIssue[] }) {
  if (!issues.length) return null;
  return <ul className="find-leads-issues">{issues.map((issue) =>
    <li key={`${issue.code}-${issue.target_id ?? ""}`}>{issue.message}</li>)}</ul>;
}

function longKeywordList(keywords: string) {
  const terms = keywords.split(/[,;\n]/).map((term) => term.trim()).filter(Boolean);
  return terms.length === 1 && terms[0].split(/\s+/).length > 4;
}

function slug(text: string) {
  return text.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "").slice(0, 40) || crypto.randomUUID().slice(0, 8);
}

/**
 * The setup page of Find leads: who to look for, where, and which signals to use.
 * Running the search opens its own page, where its leads come in.
 */
export function FindLeadsScreen({ onRunStarted }: { onOpenLeads?: () => void; onRunStarted?: (runId: string) => void }) {
  const { selectedProductId, selectedProduct, territoryApi, refreshDiscoveryRuns } = useAppData();
  const [view, setView] = useState<SearchSpecView>();
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const [running, setRunning] = useState(false);
  const [refineText, setRefineText] = useState("");
  const [newAudience, setNewAudience] = useState<{ label: string; keywords: string; channel: SpecChannel }>();
  const [placeQuery, setPlaceQuery] = useState("");
  const [cities, setCities] = useState<LocationCity[]>([]);
  const [regions, setRegions] = useState<LocationRegion[]>([]);
  const runRequest = useRef<string>();
  const productId = selectedProductId;

  const load = useCallback(async () => {
    if (!productId) return;
    try {
      setView(await territoryApi.getSearchSpec(productId));
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Couldn’t load this search.");
    }
  }, [productId, territoryApi]);

  useEffect(() => { void load(); }, [load]);

  const latestRun = view?.runs[0];
  const waiting = view?.suggestions_status === "pending" || view?.refine_pending;
  useEffect(() => {
    if (!waiting) return;
    const timer = window.setTimeout(() => void load(), 2500);
    return () => window.clearTimeout(timer);
  }, [waiting, view, load]);

  const country = view?.spec.country_code ?? null;
  useEffect(() => {
    if (!country) { setCities([]); setRegions([]); return; }
    let active = true;
    void Promise.all([territoryApi.listLocationCities(country), territoryApi.listLocationRegions(country)])
      .then(([cityList, regionList]) => { if (active) { setCities(cityList); setRegions(regionList); } })
      .catch(() => { if (active) setError("Couldn’t load places for this country."); });
    return () => { active = false; };
  }, [country, territoryApi]);

  const save = async (next: SearchSpec) => {
    if (!productId || !view) return;
    setView({ ...view, spec: next });
    setSaving(true);
    setError("");
    try {
      setView(await territoryApi.saveSearchSpec(productId, view.version, next));
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Couldn’t save this change.");
      await load();
    } finally {
      setSaving(false);
    }
  };

  const update = (change: Partial<SearchSpec>) => view && void save({ ...view.spec, ...change });
  const updateAudience = (id: string, change: Partial<SpecAudience>) => view && update({
    audiences: view.spec.audiences.map((audience) => audience.id === id ? { ...audience, ...change } : audience),
  });

  const placeOptions = useMemo(() => {
    const query = placeQuery.trim().toLowerCase();
    if (query.length < 2) return [];
    const chosen = new Set(view?.spec.places.map(({ id }) => id));
    const regionMatches: SpecPlace[] = regions
      .filter(({ name }) => name.toLowerCase().startsWith(query))
      .map(({ code, name }) => ({ kind: "region", id: code, label: name }));
    const cityMatches: SpecPlace[] = cities
      .filter(({ name }) => name.toLowerCase().startsWith(query))
      .slice(0, 8)
      .map(({ id, label }) => ({ kind: "city", id, label }));
    return [...regionMatches, ...cityMatches].filter(({ id }) => !chosen.has(id)).slice(0, 8);
  }, [placeQuery, cities, regions, view?.spec.places]);

  const run = async () => {
    if (!productId || !view) return;
    setRunning(true);
    setError("");
    runRequest.current ??= crypto.randomUUID();
    try {
      const next = await territoryApi.runSearchSpec(productId, view.version, runRequest.current);
      runRequest.current = undefined;
      setView(next);
      await refreshDiscoveryRuns().catch(() => {});
      if (next.runs[0]) onRunStarted?.(next.runs[0].id);
    } catch (cause) {
      runRequest.current = undefined;
      setError(cause instanceof Error ? cause.message : "Couldn’t start the search.");
    } finally {
      setRunning(false);
    }
  };

  const refine = async () => {
    const message = refineText.trim();
    if (!productId || !view || !message) return;
    setError("");
    try {
      setView(await territoryApi.refineSearchSpec(productId, view.version, message));
      setRefineText("");
      document.getElementById("find-leads-refine-input")?.style.removeProperty("height");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Couldn’t send that request.");
    }
  };

  if (!productId) return <section className="find-leads"><p>Choose a product to find leads for.</p></section>;
  if (!view) {
    return <section className="find-leads"><p role="status" className="find-leads-wait">
      <LoaderCircle size={16} className="sl-spin" /> Loading the search…</p>
      {error ? <p role="alert" className="audience-row-error">{error}</p> : null}</section>;
  }

  const { spec, check, suggestions } = view;
  const busy = saving || view.refine_pending;
  const searching = latestRun?.status === "running";
  const verifiable = new Map(check.signals.map(({ id, verifiable: value }) => [id, value]));
  const checked = spec.signals.filter(({ id }) => verifiable.get(id));
  const notes = spec.signals.filter(({ id }) => !verifiable.get(id));
  const updateSignal = (id: string, change: Partial<SpecSignal>) => update({
    signals: spec.signals.map((item) => item.id === id ? { ...item, ...change } : item),
  });
  const paused = new Set(view.paused_sources ?? []);
  const activeSearches = check.searches.filter(({ source_id }) => !paused.has(source_id));
  const sourceLabels = [...new Set(activeSearches.map(({ source_label }) => source_label))];
  const canRun = check.runnable && activeSearches.length > 0;
  const inSearch = new Set(spec.audiences.map(({ label }) => label.toLowerCase()));
  const openSuggestions = suggestions?.buyer_types.filter(({ label }) => !inSearch.has(label.toLowerCase())) ?? [];

  return <section className="find-leads" aria-label="Find leads">
    <header className="find-leads-header">
      <div>
        <h1>Find leads</h1>
        {selectedProduct || suggestions?.summary ? <p>{[
          selectedProduct ? `For ${selectedProduct.product_name}` : "", suggestions?.summary ?? "",
        ].filter(Boolean).join(" · ")}</p> : null}
      </div>
      <button type="button" className="secondary" disabled={view.suggestions_status === "pending"}
        onClick={() => void territoryApi.refreshSearchSuggestions(productId).then(setView, () =>
          setError("Couldn’t refresh the suggestions."))}>
        <RefreshCw size={14} /> Suggest again
      </button>
    </header>

    {view.suggestions_status === "pending" ? <p role="status" className="find-leads-wait">
      <LoaderCircle size={16} className="sl-spin" /> Working out who buys this product…</p> : null}
    {view.suggestions_status === "failed" ? <p role="alert" className="audience-row-error">
      {view.suggestions_error}</p> : null}

    <section className="find-leads-card find-leads-section">
      <h2>Who</h2>
      <div>
        <IssueList issues={issuesFor(check.issues, "audiences")} />
        <ul className="find-leads-audiences">
          {spec.audiences.map((audience) => <li key={audience.id} className={audience.selected ? "" : "is-off"}>
            <label className="find-leads-check">
              <input type="checkbox" checked={audience.selected} disabled={busy}
                onChange={(event) => updateAudience(audience.id, { selected: event.target.checked })} />
              <strong>{audience.label}</strong>
            </label>
            <input aria-label={`Search words for ${audience.label}`} defaultValue={audience.keywords} disabled={busy}
              key={`${audience.id}:${view.version}`} placeholder="Search terms, separated by commas"
              title="Each comma-separated term runs as its own search"
              onBlur={(event) => event.target.value.trim() !== audience.keywords
                && updateAudience(audience.id, { keywords: event.target.value.trim() })} />
            <select aria-label={`How to find ${audience.label}`} value={audience.channel} disabled={busy}
              onChange={(event) => updateAudience(audience.id, { channel: event.target.value as SpecChannel })}>
              {(Object.keys(CHANNEL_LABEL) as SpecChannel[]).map((channel) =>
                <option key={channel} value={channel}>{CHANNEL_LABEL[channel]}</option>)}
            </select>
            <button type="button" className="find-leads-icon" aria-label={`Remove ${audience.label}`} disabled={busy}
              onClick={() => update({ audiences: spec.audiences.filter(({ id }) => id !== audience.id) })}>
              <X size={14} />
            </button>
            {longKeywordList(audience.keywords) ? <p className="find-leads-hint">One long list of words finds poor
              matches. Separate business types with commas, e.g. “plumber, electrician”.</p> : null}
            <IssueList issues={issuesFor(check.issues, "audiences", audience.id)} />
          </li>)}
        </ul>
        {newAudience ? <form className="find-leads-add" onSubmit={(event) => {
          event.preventDefault();
          if (!newAudience.label.trim()) return;
          update({ audiences: [...spec.audiences, {
            id: slug(newAudience.label), label: newAudience.label.trim(), keywords: newAudience.keywords.trim(),
            channel: newAudience.channel, selected: true,
          }] });
          setNewAudience(undefined);
        }}>
          <input autoFocus aria-label="Audience name" placeholder="Audience, e.g. Property managers" value={newAudience.label}
            onChange={(event) => setNewAudience({ ...newAudience, label: event.target.value })} />
          <input aria-label="Search terms" placeholder="Search terms, e.g. property manager, condo management"
            value={newAudience.keywords} onChange={(event) => setNewAudience({ ...newAudience, keywords: event.target.value })} />
          <select aria-label="How to find them" value={newAudience.channel}
            onChange={(event) => setNewAudience({ ...newAudience, channel: event.target.value as SpecChannel })}>
            {(Object.keys(CHANNEL_LABEL) as SpecChannel[]).map((channel) =>
              <option key={channel} value={channel}>{CHANNEL_LABEL[channel]}</option>)}
          </select>
          <button type="submit" className="secondary">Add</button>
          <button type="button" className="secondary" onClick={() => setNewAudience(undefined)}>Cancel</button>
        </form> : <button type="button" className="find-leads-link" disabled={busy || spec.audiences.length >= 8}
          onClick={() => setNewAudience({ label: "", keywords: "", channel: "local" })}><Plus size={14} /> Add your own</button>}
        {openSuggestions.length ? <details className="find-leads-suggestions">
          <summary>Suggested buyers ({openSuggestions.length})</summary>
          <ul className="find-leads-buyers">
            {openSuggestions.map((buyer) => <li key={buyer.label}>
              <div>
                <strong>{buyer.label}</strong>
                <span className={`find-leads-reach is-${buyer.reach}`}
                  title={buyer.sources.length ? `Found through ${buyer.sources.join(", ")}` : "No connected source lists these"}>
                  {REACH_LABEL[buyer.reach]}</span>
                {buyer.why ? <p title={buyer.why}>{buyer.why}</p> : null}
              </div>
              <button type="button" className="secondary find-leads-small"
                disabled={busy || spec.audiences.length >= 8} onClick={() => update({ audiences: [...spec.audiences, {
                  id: slug(buyer.label), label: buyer.label, keywords: buyer.keywords, channel: buyer.channel, selected: true,
                }] })}><Plus size={14} /> Add</button>
            </li>)}
          </ul>
          {suggestions?.missing_sources.length ? <p className="find-leads-muted">
            {suggestions.missing_sources.length === 1 ? "1 more source" : `${suggestions.missing_sources.length} more sources`}
            {" "}would find more buyers: {suggestions.missing_sources.map(({ label }) => label).join(", ")}</p> : null}
        </details> : null}
      </div>
    </section>

    <section className="find-leads-card find-leads-section">
      <h2>Where</h2>
      <div>
        <div className="find-leads-where">
          <select aria-label="Country" value={spec.country_code ?? ""} disabled={busy} onChange={(event) => update({
            country_code: (event.target.value || null) as SearchSpec["country_code"], places: [],
          })}>
            <option value="">Choose a country</option>
            {COUNTRIES.map(({ code, name }) => <option key={code} value={code}>{name}</option>)}
          </select>
          <div className="find-leads-place-picker">
            <input aria-label="Add a city or province/state" value={placeQuery}
              disabled={busy || !spec.country_code || spec.places.length >= MAX_PLACES}
              placeholder={!spec.country_code ? "Choose a country first"
                : spec.places.length >= MAX_PLACES ? `Up to ${MAX_PLACES} places`
                : spec.country_code === "US" ? "Add a city or state" : "Add a city or province"}
              onChange={(event) => setPlaceQuery(event.target.value)} />
            {placeOptions.length ? <ul role="listbox" className="find-leads-place-options">
              {placeOptions.map((place) => <li key={place.id}><button type="button" onClick={() => {
                update({ places: [...spec.places, place] });
                setPlaceQuery("");
              }}>{place.label}{place.kind === "region" ? " (whole province/state)" : ""}</button></li>)}
            </ul> : null}
          </div>
        </div>
        {spec.places.length ? <ul className="find-leads-chips">{spec.places.map((place) => <li key={place.id}>
          {place.label}
          <button type="button" aria-label={`Remove ${place.label}`} disabled={busy}
            onClick={() => update({ places: spec.places.filter(({ id }) => id !== place.id) })}><X size={12} /></button>
        </li>)}</ul> : null}
        <IssueList issues={[...issuesFor(check.issues, "country"), ...check.issues.filter(({ field }) => field === "places")]} />
      </div>
    </section>

    <section className="find-leads-card find-leads-section">
      <h2>Filters</h2>
      <div>
        {checked.length ? <ul className="find-leads-signals">{checked.map((signal) =>
          <li key={signal.id} className={signal.enabled ? "" : "is-off"}>
            <label className="find-leads-check">
              <input type="checkbox" checked={signal.enabled} disabled={busy}
                onChange={(event) => updateSignal(signal.id, { enabled: event.target.checked })} />
              <span>{signal.label}</span>
            </label>
            <select aria-label={`How to use ${signal.label}`} value={signal.mode} disabled={busy || !signal.enabled}
              onChange={(event) => updateSignal(signal.id, { mode: event.target.value as SpecSignalMode })}>
              <option value="preferred">Nice to have</option>
              <option value="required">Must have</option>
              <option value="excluded">Exclude</option>
            </select>
            <IssueList issues={issuesFor(check.issues, "signals", signal.id)} />
          </li>)}</ul>
          : <p className="find-leads-muted">No filters. Describe one in the box below, e.g. “only businesses without a website”.</p>}
        {notes.length ? <details className="find-leads-notes">
          <summary>{notes.length === 1 ? "1 note" : `${notes.length} notes`} for review</summary>
          <p className="find-leads-muted">The connected sources can’t check these, so they don’t filter the search.</p>
          <ul>{notes.map((signal) => <li key={signal.id} className={signal.enabled ? "" : "is-off"}>
            <label className="find-leads-check" title={signal.evidence_needed}>
              <input type="checkbox" checked={signal.enabled} disabled={busy}
                onChange={(event) => updateSignal(signal.id, { enabled: event.target.checked })} />
              <span>{signal.label}</span>
            </label>
            <IssueList issues={issuesFor(check.issues, "signals", signal.id)} />
          </li>)}</ul>
        </details> : null}
      </div>
    </section>

    {error ? <p role="alert" className="audience-row-error">{error}</p> : null}

    <form className="find-leads-refine" onSubmit={(event) => { event.preventDefault(); void refine(); }}>
      <label htmlFor="find-leads-refine-input" className="sr-only">Ask ScoutLead to change the search</label>
      <div>
        <textarea id="find-leads-refine-input" rows={1} value={refineText} disabled={view.refine_pending}
          placeholder="Describe a change, e.g. add Ottawa, only businesses without a website"
          onChange={(event) => setRefineText(event.target.value)}
          onInput={(event) => {
            // One line until the request needs more, then grow with it.
            const box = event.currentTarget;
            box.style.height = "auto";
            box.style.height = `${Math.min(box.scrollHeight, 160)}px`;
          }}
          onKeyDown={(event) => {
            if (event.key === "Enter" && !event.shiftKey) { event.preventDefault(); void refine(); }
          }} />
        <button type="submit" className="runbtn" aria-label="Send" disabled={view.refine_pending || !refineText.trim()}>
          {view.refine_pending ? <LoaderCircle size={16} className="sl-spin" /> : <ArrowUp size={16} />}
        </button>
      </div>
      {view.refine_pending ? <p role="status" className="find-leads-muted">Updating the search…</p>
        : view.refine_reply ? <p role="status" className={view.refine_error ? "audience-row-error" : "find-leads-reply"}>
          {view.refine_reply}</p> : null}
    </form>

    <footer className="find-leads-run">
      <div>
        <label className="find-leads-limit">
          Find
          <input type="number" min={1} max={100} defaultValue={spec.limit} key={`limit:${view.version}`} disabled={busy}
            aria-label="Leads to find" onBlur={(event) => {
              const value = Math.max(1, Math.min(100, Number(event.target.value) || 25));
              if (value !== spec.limit) update({ limit: value });
            }} />
          leads
          {canRun ? <span className="find-leads-muted"> · {activeSearches.length} {activeSearches.length === 1 ? "search" : "searches"} via {sourceLabels.join(", ")}</span> : null}
        </label>
        {!canRun ? <p className="find-leads-muted">{check.runnable ? "No connected source can run this search right now."
          : "Complete the items marked above to run this search."}</p> : null}
        <IssueList issues={[...issuesFor(check.issues, "limit"), ...issuesFor(check.issues, "sources")]} />
        {view.source_notices?.length ? <ul className="find-leads-issues">
          {view.source_notices.map((notice) => <li key={notice}>{notice}</li>)}</ul> : null}
      </div>
      {searching && latestRun ? <button type="button" className="secondary" onClick={() => onRunStarted?.(latestRun.id)}>
        Searching… view progress <ArrowRight size={14} /></button>
        : <button type="button" className="runbtn" disabled={!canRun || busy || running}
          onClick={() => void run()}>{running ? "Starting…" : "Run search"}</button>}
    </footer>
  </section>;
}
