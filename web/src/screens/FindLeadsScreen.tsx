import { ArrowRight, ArrowUp, Check, ChevronDown, ChevronRight, ExternalLink, LoaderCircle, MapPin, Plus, RefreshCw, X } from "lucide-react";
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
// Matches the server cap on leads per run (MAX_LEADS_PER_RUN).
const MAX_LEADS = 40;
const LIMIT_PRESETS = [10, 25, 40];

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
  const { selectedProductId, territoryApi, refreshDiscoveryRuns } = useAppData();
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
  const limitMenu = useRef<HTMLDetailsElement>(null);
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

  useEffect(() => {
    // The leads picker is a <details>: close it when the click lands elsewhere.
    const close = (event: MouseEvent) => {
      const menu = limitMenu.current;
      if (menu?.open && !menu.contains(event.target as Node)) menu.open = false;
    };
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, []);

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
  const selectedAudiences = spec.audiences.filter(({ selected }) => selected);
  const longLists = selectedAudiences.filter(({ keywords }) => longKeywordList(keywords));
  const whoDone = selectedAudiences.length > 0 && !check.issues.some(({ field }) => field === "audiences");
  const whereDone = Boolean(spec.country_code && spec.places.length)
    && !check.issues.some(({ field }) => field === "country" || field === "places");
  const blocker = check.issues.find(({ field }) => field !== "signals")?.message
    ?? (check.runnable ? "No connected source can run this search right now." : "");
  const enabledNotes = notes.filter(({ enabled }) => enabled).length;
  const typing = Boolean(refineText.trim());
  const setLimit = (value: number) => {
    const next = Math.max(1, Math.min(MAX_LEADS, Math.round(value) || 25));
    if (limitMenu.current) limitMenu.current.open = false;
    if (next !== spec.limit) update({ limit: next });
  };

  return <section className="find-leads" aria-label="Find leads">
    {view.suggestions_status === "pending" ? <p role="status" className="find-leads-wait">
      <LoaderCircle size={16} className="sl-spin" /> Working out who buys this product…</p> : null}
    {view.suggestions_status === "failed" ? <p role="alert" className="audience-row-error">
      {view.suggestions_error}</p> : null}

    <section className="find-leads-card find-leads-section">
      <div>
        <header className="find-leads-section-head">
          <span className="find-leads-legend">
            <StepMark done={whoDone} step={1} />
            <h2>Who</h2>
          </span>
          <span>{spec.audiences.length ? `${selectedAudiences.length} of ${spec.audiences.length} in this search` : "Add the businesses that buy"}</span>
        </header>
        <IssueList issues={issuesFor(check.issues, "audiences")} />
        <ul className="find-leads-audiences">
          {spec.audiences.map((audience) => <li key={audience.id} className={audience.selected ? "" : "is-off"}>
            <label className="find-leads-switch" title={audience.selected ? "In this search" : "Left out of this search"}>
              <input type="checkbox" checked={audience.selected} disabled={busy}
                aria-label={`Include ${audience.label}`}
                onChange={(event) => updateAudience(audience.id, { selected: event.target.checked })} />
              <span aria-hidden="true" />
            </label>
            <strong title={audience.label}>{audience.label}</strong>
            <input aria-label={`Search words for ${audience.label}`} defaultValue={audience.keywords} disabled={busy}
              className={audience.selected && longKeywordList(audience.keywords) ? "is-warning" : ""}
              key={`${audience.id}:${view.version}`} placeholder="Search terms, separated by commas"
              title={audience.keywords || "Each comma-separated term runs as its own search"}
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
            {audience.selected ? <IssueList issues={issuesFor(check.issues, "audiences", audience.id)} /> : null}
          </li>)}
        </ul>
        {longLists.length ? <p className="find-leads-hint">
          {longLists.length === 1 ? `“${longLists[0].label}” uses` : `${longLists.length} audiences use`} one long
          list of words, which finds poor matches. Separate business types with commas, e.g. “plumber, electrician”.
        </p> : null}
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
        </form> : <div className="find-leads-who-actions">
          <button type="button" className="find-leads-link" disabled={busy || spec.audiences.length >= 8}
            onClick={() => setNewAudience({ label: "", keywords: "", channel: "local" })}><Plus size={14} /> Add your own</button>
          <button type="button" className="find-leads-link" disabled={view.suggestions_status === "pending"}
            onClick={() => void territoryApi.refreshSearchSuggestions(productId).then(setView, () =>
              setError("Couldn’t refresh the suggestions."))}><RefreshCw size={13} /> Suggest again</button>
        </div>}
        {openSuggestions.length ? <details className="find-leads-suggestions">
          <summary><ChevronRight size={13} aria-hidden="true" />Suggested buyers <em>{openSuggestions.length}</em></summary>
          <div className="find-leads-reveal">
            {suggestions?.summary ? <p className="find-leads-summary">{suggestions.summary}</p> : null}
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
          </div>
        </details> : null}
      </div>
    </section>

    <section className="find-leads-card find-leads-section">
      <div>
        <header className="find-leads-section-head">
          <span className="find-leads-legend">
            <StepMark done={whereDone} step={2} />
            <h2>Where</h2>
          </span>
          <span>{spec.places.length ? `${spec.places.length} of ${MAX_PLACES} places` : "Up to 5 cities or provinces/states"}</span>
        </header>
        <div className="find-leads-where">
          <select aria-label="Country" value={spec.country_code ?? ""} disabled={busy} onChange={(event) => update({
            country_code: (event.target.value || null) as SearchSpec["country_code"], places: [],
          })}>
            <option value="">Choose a country</option>
            {COUNTRIES.map(({ code, name }) => <option key={code} value={code}>{name}</option>)}
          </select>
          <div className="find-leads-place-picker">
            <MapPin size={14} aria-hidden="true" />
            <input aria-label="Add a city or province/state" value={placeQuery}
              disabled={busy || !spec.country_code || spec.places.length >= MAX_PLACES}
              placeholder={!spec.country_code ? "Choose a country first"
                : spec.places.length >= MAX_PLACES ? `Up to ${MAX_PLACES} places`
                : spec.country_code === "US" ? "Add a city or state" : "Add a city or province"}
              onChange={(event) => setPlaceQuery(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === "Enter" && placeOptions[0]) {
                  event.preventDefault();
                  update({ places: [...spec.places, placeOptions[0]] });
                  setPlaceQuery("");
                }
                if (event.key === "Escape") setPlaceQuery("");
              }} />
            {placeOptions.length ? <ul role="listbox" className="find-leads-place-options">
              {placeOptions.map((place) => <li key={place.id}><button type="button" onClick={() => {
                update({ places: [...spec.places, place] });
                setPlaceQuery("");
              }}>{place.label}{place.kind === "region" ? <small> whole province/state</small> : null}</button></li>)}
            </ul> : null}
          </div>
        </div>
        {spec.places.length ? <ul className="find-leads-chips">{spec.places.map((place) => <li key={place.id}>
          {place.label.split(",")[0]}
          <button type="button" aria-label={`Remove ${place.label}`} disabled={busy}
            onClick={() => update({ places: spec.places.filter(({ id }) => id !== place.id) })}><X size={12} /></button>
        </li>)}</ul> : null}
        <IssueList issues={[...issuesFor(check.issues, "country"), ...check.issues.filter(({ field }) => field === "places")]} />
      </div>
    </section>

    <section className="find-leads-card find-leads-section">
      <div>
        <header className="find-leads-section-head">
          <span className="find-leads-legend">
            <StepMark done={checked.some(({ enabled }) => enabled)} optional step={3} />
            <h2>Filters</h2>
          </span>
          <span>Optional</span>
        </header>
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
          : <p className="find-leads-muted">No filters yet. Describe one below, e.g. “only businesses without a website”.</p>}
        {notes.length ? <details className="find-leads-notes">
          <summary><ChevronRight size={13} aria-hidden="true" />Notes for review <em>{enabledNotes}/{notes.length}</em></summary>
          <div className="find-leads-reveal">
            <p className="find-leads-muted">The connected sources can’t check these, so they don’t filter the search.
              They’re kept as reminders when you review leads.</p>
            <ul>{notes.map((signal) => <li key={signal.id} className={signal.enabled ? "" : "is-off"}>
              <label className="find-leads-check" title={signal.evidence_needed}>
                <input type="checkbox" checked={signal.enabled} disabled={busy}
                  onChange={(event) => updateSignal(signal.id, { enabled: event.target.checked })} />
                <span>{signal.label}</span>
              </label>
            </li>)}</ul>
          </div>
        </details> : null}
      </div>
    </section>

    <section className="find-leads-card find-leads-section">
      <div>
        <header className="find-leads-section-head">
          <span className="find-leads-legend">
            <StepMark done={Boolean(spec.evidence_main) || (spec.sources ?? []).some(({ enabled }) => enabled)} optional step={4} />
            <h2>Evidence</h2>
          </span>
          <span>Optional</span>
        </header>
        <div className="find-leads-evidence">
          <label>
            <span>Rank leads by</span>
            <select aria-label="Main evidence type" value={spec.evidence_main ?? ""} disabled={busy}
              onChange={(event) => {
                const main = (event.target.value || null) as SearchSpec["evidence_main"];
                update({ evidence_main: main, evidence_second: spec.evidence_second === main ? null : spec.evidence_second ?? null });
              }}>
              <option value="">Default order</option>
              {EVIDENCE_CHOICES.map(({ value, label }) => <option key={value} value={value}>{label}</option>)}
            </select>
          </label>
          <label>
            <span>Then</span>
            <select aria-label="Second evidence type" value={spec.evidence_second ?? ""} disabled={busy || !spec.evidence_main}
              onChange={(event) => update({ evidence_second: (event.target.value || null) as SearchSpec["evidence_second"] })}>
              <option value="">Default order</option>
              {EVIDENCE_CHOICES.filter(({ value }) => value !== spec.evidence_main).map(({ value, label }) =>
                <option key={value} value={value}>{label}</option>)}
            </select>
          </label>
        </div>
        {(spec.sources ?? []).length ? <>
          <p className="find-leads-muted">Public lists where these buyers may appear, suggested by AI. Open the link
            before switching one on. Each run reads the lists you switch on, and a listing counts as evidence only
            when it matches a business by website, phone, or name and address.</p>
          <ul className="find-leads-signals find-leads-lists">{(spec.sources ?? []).map((source) =>
            <li key={source.id} className={source.enabled ? "" : "is-off"}>
              <label className="find-leads-check" title={source.filter || source.shows}>
                <input type="checkbox" checked={source.enabled} disabled={busy}
                  onChange={(event) => update({ sources: (spec.sources ?? []).map((item) =>
                    item.id === source.id ? { ...item, enabled: event.target.checked } : item) })} />
                <span>{source.name}{source.shows ? <small> {source.shows}</small> : null}</span>
              </label>
              <a href={source.url} target="_blank" rel="noreferrer noopener" className="find-leads-list-link">
                {hostOf(source.url)} <ExternalLink size={11} aria-hidden="true" />
              </a>
            </li>)}</ul>
        </> : <p className="find-leads-muted">No public lists suggested for this product.</p>}
      </div>
    </section>

    {error ? <p role="alert" className="audience-row-error">{error}</p> : null}

    <footer className="find-leads-composer">
      {view.refine_pending ? <p role="status" className="find-leads-reply is-pending">
        <LoaderCircle size={13} className="sl-spin" /> Updating the search…</p>
        : view.refine_reply ? <p role="status" className={view.refine_error ? "find-leads-reply is-error" : "find-leads-reply"}>
          {view.refine_reply}</p> : null}
      <form className="find-leads-composer-bar" onSubmit={(event) => {
        event.preventDefault();
        if (typing) void refine();
        else if (searching && latestRun) onRunStarted?.(latestRun.id);
        else if (canRun && !busy && !running) void run();
      }}>
        <label htmlFor="find-leads-refine-input" className="sr-only">Describe a change to the search</label>
        <textarea id="find-leads-refine-input" rows={1} value={refineText} disabled={view.refine_pending}
          placeholder="Describe a change, e.g. add Ottawa"
          onChange={(event) => setRefineText(event.target.value)}
          onInput={(event) => {
            // One line until the request needs more, then grow with it.
            const box = event.currentTarget;
            box.style.height = "auto";
            box.style.height = `${Math.min(box.scrollHeight, 140)}px`;
            box.style.overflowY = box.scrollHeight > 140 ? "auto" : "hidden";
          }}
          onKeyDown={(event) => {
            if (event.key === "Enter" && !event.shiftKey) { event.preventDefault(); if (typing) void refine(); }
          }} />
        <details className="find-leads-limit" ref={limitMenu}>
          <summary title="How many leads to find">{spec.limit} leads <ChevronDown size={13} aria-hidden="true" /></summary>
          <div className="find-leads-limit-menu" role="group" aria-label="Leads to find">
            {LIMIT_PRESETS.map((value) => <button type="button" key={value} disabled={busy}
              className={value === spec.limit ? "active" : ""} onClick={() => setLimit(value)}>{value}</button>)}
            <input type="number" min={1} max={MAX_LEADS} defaultValue={spec.limit} key={`limit:${view.version}`}
              aria-label="Other number of leads" disabled={busy}
              onKeyDown={(event) => { if (event.key === "Enter") { event.preventDefault(); setLimit(Number(event.currentTarget.value)); } }}
              onBlur={(event) => setLimit(Number(event.target.value))} />
          </div>
        </details>
        {typing ? <button type="submit" className="runbtn find-leads-go" disabled={view.refine_pending}>
          <ArrowUp size={15} /> Apply</button>
          : searching && latestRun ? <button type="submit" className="secondary find-leads-go">
            <LoaderCircle size={14} className="sl-spin" /> View progress <ArrowRight size={14} /></button>
          : <button type="submit" className="runbtn find-leads-go" disabled={!canRun || busy || running}>
            {running ? <><LoaderCircle size={14} className="sl-spin" /> Starting…</> : <>Run search <ArrowRight size={14} /></>}
          </button>}
      </form>
      <p className="find-leads-status">
        {saving ? <span>Saving…</span> : null}
        {typing ? <span>Apply changes the setup above; you run it when it looks right.</span>
          : canRun ? <span>{activeSearches.length} {activeSearches.length === 1 ? "search" : "searches"} via {sourceLabels.join(", ")}</span>
          : blocker ? <span className="is-blocked">{blocker}</span> : null}
        {(view.source_notices ?? []).map((notice) => <span key={notice} className="is-notice">{notice}</span>)}
      </p>
    </footer>
  </section>;
}

function StepMark({ done, optional = false, step }: { done: boolean; optional?: boolean; step: number }) {
  return <span className={`find-leads-step ${done ? "is-done" : optional ? "is-optional" : ""}`} aria-hidden="true">
    {done ? <Check size={8} strokeWidth={3} /> : step}
  </span>;
}

const EVIDENCE_CHOICES: { value: NonNullable<SearchSpec["evidence_main"]>; label: string }[] = [
  { value: "need", label: "Visible need" },
  { value: "trigger", label: "Recent event" },
  { value: "fit_fact", label: "Specific fit" },
];

function hostOf(url: string) {
  try { return new URL(url).hostname.replace(/^www\./, ""); } catch { return url; }
}
