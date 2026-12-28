import { ArrowRight, ArrowUp, Check, ChevronDown, ExternalLink, LoaderCircle, MapPin, Plus, RefreshCw, X } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useAppData } from "../state/app-data";
import type {
  BuyerSuggestions, LocationCity, LocationRegion, SearchSpec, SearchSpecView, SpecAudience,
  SpecIssue, SpecPlace, SpecPublicSource, SpecSignal, SpecSignalMode,
} from "../types/domain";

const COUNTRIES = [{ code: "CA", name: "Canada" }, { code: "US", name: "United States" }] as const;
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
  // Only a reply to a request sent from this screen shows, and it goes once the search changes again.
  const [replyOpen, setReplyOpen] = useState(false);
  const [newAudience, setNewAudience] = useState<{ label: string; keywords: string }>();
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
    setReplyOpen(false);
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
      setReplyOpen(true);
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
  // A "nice to have" written in words is read from each lead's website during the run.
  const fromWebsite = new Set(check.signals.filter(({ read_from_website }) => read_from_website).map(({ id }) => id));
  // Checkable filters, plus any must-have or exclude that can't be checked: it blocks the run until turned off.
  const unavailable = new Map(check.signals.map(({ id, unavailable_reason }) => [id, unavailable_reason]));
  const checked = spec.signals.filter(({ id, enabled, mode }) =>
    verifiable.get(id) || fromWebsite.has(id) || unavailable.get(id) || (enabled && mode !== "preferred"));
  const updateSignal = (id: string, change: Partial<SpecSignal>) => update({
    signals: spec.signals.map((item) => item.id === id ? { ...item, ...change } : item),
  });
  const paused = new Set(view.paused_sources ?? []);
  const activeSearches = check.searches.filter(({ source_id }) => !paused.has(source_id));
  const sourceLabels = [...new Set(activeSearches.map(({ source_label }) => source_label))];
  const listsOn = (spec.sources ?? []).filter(({ enabled }) => enabled).length;
  const canRun = check.runnable && (activeSearches.length > 0 || listsOn > 0);
  const criteria = rankedCriteria(spec, suggestions);
  const onCount = criteria.filter((criterion) => criterion.kind === "list" ? criterion.item.enabled : criterion.item.selected).length;
  // A suggestion not yet in the search joins it when switched on.
  const setList = (source: SpecPublicSource, inSpec: boolean, enabled: boolean) => update({
    sources: inSpec
      ? (spec.sources ?? []).map((item) => item.id === source.id ? { ...item, enabled } : item)
      : [...(spec.sources ?? []), { ...source, enabled }].slice(0, 6),
  });
  const setType = (audience: SpecAudience, inSpec: boolean, selected: boolean) => inSpec
    ? updateAudience(audience.id, { selected })
    : update({ audiences: [...spec.audiences, { ...audience, selected }] });
  const selectedAudiences = spec.audiences.filter(({ selected }) => selected);
  const longLists = selectedAudiences.filter(({ keywords }) => longKeywordList(keywords));
  const whoDone = onCount > 0 && !check.issues.some(({ field }) => field === "audiences");
  const whereDone = Boolean(spec.country_code && spec.places.length)
    && !check.issues.some(({ field }) => field === "country" || field === "places");
  // Issues about business types, places and filters already show beside them; repeat only the others here.
  const blocker = check.issues.find(({ field, target_id }) => field === "limit" || field === "sources"
    || (field === "signals" && !target_id))?.message
    ?? (check.runnable ? "No connected source can run this search right now." : "");
  const typing = Boolean(refineText.trim());
  const setLimit = (value: number) => {
    const next = Math.max(1, Math.min(MAX_LEADS, Math.round(value) || 25));
    if (limitMenu.current) limitMenu.current.open = false;
    if (next !== spec.limit) update({ limit: next });
  };

  return <section className="find-leads" aria-label="Find leads">
    {view.suggestions_status === "pending" ? <p role="status" className="find-leads-wait">
      <LoaderCircle size={16} className="sl-spin" /> Working out who buys this product and checking the lists it
      suggests. This can take a minute or two; you can keep editing meanwhile.</p> : null}
    {view.suggestions_status === "failed" ? <p role="alert" className="audience-row-error">
      {view.suggestions_error}</p> : null}

    <section className="find-leads-card find-leads-section">
      <div>
        <header className="find-leads-section-head">
          <span className="find-leads-legend">
            <StepMark done={whoDone} step={1} />
            <h2>Who to find</h2>
          </span>
          <span>{onCount ? `${onCount} on` : "Switch on what to search"}</span>
        </header>
        {suggestions?.summary ? <p className="find-leads-summary">{suggestions.summary}</p> : null}
        <p className="find-leads-muted">Suggested for this product, most reliable first. Change any of it.</p>
        <IssueList issues={issuesFor(check.issues, "audiences")} />
        <ul className="find-leads-criteria">
          {criteria.map((criterion) => criterion.kind === "list"
            ? <li key={`list:${criterion.item.id}`} className={criterion.item.enabled ? "" : "is-off"}>
              <label className="find-leads-switch" title={criterion.item.enabled ? "In this search" : "Left out of this search"}>
                <input type="checkbox" checked={criterion.item.enabled} disabled={busy}
                  aria-label={`Search ${criterion.item.name}`}
                  onChange={(event) => setList(criterion.item, criterion.inSpec, event.target.checked)} />
                <span aria-hidden="true" />
              </label>
              <div className="find-leads-criterion">
                <span className="find-leads-criterion-title">
                  <strong title={criterion.item.name}>{criterion.item.name}</strong>
                  <span className="find-leads-criterion-kind">Public list</span>
                  <a href={criterion.item.url} target="_blank" rel="noreferrer noopener" className="find-leads-list-link">
                    {hostOf(criterion.item.url)} <ExternalLink size={11} aria-hidden="true" />
                  </a>
                </span>
                {criterion.item.shows ? <p>{criterion.item.shows}</p> : null}
              </div>
              {criterion.inSpec ? <button type="button" className="find-leads-icon" aria-label={`Remove ${criterion.item.name}`}
                disabled={busy} onClick={() => update({ sources: (spec.sources ?? []).filter(({ id }) => id !== criterion.item.id) })}>
                <X size={14} />
              </button> : <span />}
            </li>
            : <li key={`type:${criterion.item.label}`} className={criterion.item.selected ? "" : "is-off"}>
              <label className="find-leads-switch" title={criterion.item.selected ? "In this search" : "Left out of this search"}>
                <input type="checkbox" checked={criterion.item.selected} disabled={busy || (!criterion.inSpec && spec.audiences.length >= 8)}
                  aria-label={`Include ${criterion.item.label}`}
                  onChange={(event) => setType(criterion.item, criterion.inSpec, event.target.checked)} />
                <span aria-hidden="true" />
              </label>
              <div className="find-leads-criterion">
                <span className="find-leads-criterion-title">
                  <strong title={criterion.item.label}>{criterion.item.label}</strong>
                </span>
                {criterion.item.why ? <p>{criterion.item.why}</p> : null}
                {criterion.inSpec ? <input aria-label={`Search words for ${criterion.item.label}`} defaultValue={criterion.item.keywords}
                  disabled={busy} key={`${criterion.item.id}:${view.version}`} placeholder="Search terms, separated by commas"
                  className={criterion.item.selected && longKeywordList(criterion.item.keywords) ? "is-warning" : ""}
                  title={criterion.item.keywords || "Each comma-separated term runs as its own search"}
                  onBlur={(event) => event.target.value.trim() !== criterion.item.keywords
                    && updateAudience(criterion.item.id, { keywords: event.target.value.trim() })} /> : null}
                {criterion.inSpec && criterion.item.selected ? <IssueList issues={issuesFor(check.issues, "audiences", criterion.item.id)} /> : null}
              </div>
              {criterion.inSpec ? <button type="button" className="find-leads-icon" aria-label={`Remove ${criterion.item.label}`}
                disabled={busy} onClick={() => update({ audiences: spec.audiences.filter(({ id }) => id !== criterion.item.id) })}>
                <X size={14} />
              </button> : <span />}
            </li>)}
        </ul>
        {longLists.length ? <p className="find-leads-hint">
          {longLists.length === 1 ? `“${longLists[0].label}” uses` : `${longLists.length} business types use`} one long
          list of words, which finds poor matches. Separate business types with commas, e.g. “plumber, electrician”.
        </p> : null}
        {newAudience ? <form className="find-leads-add" onSubmit={(event) => {
          event.preventDefault();
          if (!newAudience.label.trim()) return;
          update({ audiences: [...spec.audiences, {
            id: slug(newAudience.label), label: newAudience.label.trim(), keywords: newAudience.keywords.trim(),
            channel: "local", selected: true,
          }] });
          setNewAudience(undefined);
        }}>
          <input autoFocus aria-label="Business type" placeholder="Business type, e.g. Property managers" value={newAudience.label}
            onChange={(event) => setNewAudience({ ...newAudience, label: event.target.value })} />
          <input aria-label="Search terms" placeholder="Search terms, e.g. property manager, condo management"
            value={newAudience.keywords} onChange={(event) => setNewAudience({ ...newAudience, keywords: event.target.value })} />
          <button type="submit" className="secondary">Add</button>
          <button type="button" className="secondary" onClick={() => setNewAudience(undefined)}>Cancel</button>
        </form> : <div className="find-leads-who-actions">
          <button type="button" className="find-leads-link" disabled={busy || spec.audiences.length >= 8}
            onClick={() => setNewAudience({ label: "", keywords: "" })}><Plus size={14} /> Add your own</button>
          <button type="button" className="find-leads-link" disabled={view.suggestions_status === "pending"}
            onClick={() => { setReplyOpen(false); void territoryApi.refreshSearchSuggestions(productId).then(setView, () =>
              setError("Couldn’t refresh the suggestions.")); }}><RefreshCw size={13} /> Suggest again</button>
        </div>}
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
              <input type="checkbox" checked={signal.enabled} disabled={busy || (!signal.enabled && Boolean(unavailable.get(signal.id)))}
                onChange={(event) => updateSignal(signal.id, { enabled: event.target.checked })} />
              <span>{signal.label}</span>
            </label>
            <select aria-label={`How to use ${signal.label}`} value={signal.mode} disabled={busy || !signal.enabled || Boolean(unavailable.get(signal.id))}
              onChange={(event) => updateSignal(signal.id, { mode: event.target.value as SpecSignalMode })}>
              <option value="preferred">Nice to have</option>
              <option value="required">Must have</option>
              <option value="excluded">Exclude</option>
            </select>
            <IssueList issues={issuesFor(check.issues, "signals", signal.id)} />
            {!signal.enabled && unavailable.get(signal.id) ? <small>{unavailable.get(signal.id)}</small>
              : fromWebsite.has(signal.id) ? <small>Read from each lead's website</small> : null}
          </li>)}</ul>
          : <p className="find-leads-muted">No filters yet. Describe one below, e.g. “only businesses without a website”.</p>}
      </div>
    </section>

    {error ? <p role="alert" className="audience-row-error">{error}</p> : null}

    <footer className="find-leads-composer">
      {view.refine_pending ? <p role="status" className="find-leads-reply is-pending">
        <LoaderCircle size={13} className="sl-spin" /> Updating the search…</p>
        : replyOpen && view.refine_reply ? <p role="status" className={view.refine_error ? "find-leads-reply is-error" : "find-leads-reply"}>
          <span>{view.refine_reply}</span>
          <button type="button" className="find-leads-reply-close" aria-label="Close this reply"
            onClick={() => setReplyOpen(false)}><X size={13} /></button></p> : null}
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
          : canRun ? <span>{[
            activeSearches.length ? `${activeSearches.length} ${activeSearches.length === 1 ? "search" : "searches"} via ${sourceLabels.join(", ")}` : "",
            listsOn ? `${listsOn} public ${listsOn === 1 ? "list" : "lists"}` : "",
          ].filter(Boolean).join(" + ")}</span>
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

type Criterion =
  | { kind: "list"; item: SpecPublicSource; inSpec: boolean; index: number }
  | { kind: "type"; item: SpecAudience; inSpec: boolean; index: number };

/**
 * Everything the search can look for, in one list: the search's own items, then suggestions not in it yet
 * (switched off). Public lists name the businesses themselves, so they come before business types; within
 * each kind, the AI's strength rating orders them. A business type no connected source can find goes last.
 */
function rankedCriteria(spec: SearchSpec, suggestions?: BuyerSuggestions | null): Criterion[] {
  const strength = (value?: number | null) => value ?? 3;
  const urls = new Set((spec.sources ?? []).map(({ url }) => url));
  const labels = new Set(spec.audiences.map(({ label }) => label.toLowerCase()));
  const lists: Criterion[] = [
    ...(spec.sources ?? []).map((item) => ({ kind: "list" as const, item, inSpec: true })),
    ...(suggestions?.public_sources ?? []).filter(({ url }) => !urls.has(url))
      .map((item) => ({ kind: "list" as const, item: { ...item, enabled: false }, inSpec: false })),
  ].map((criterion, index) => ({ ...criterion, index }));
  const types: Criterion[] = [
    ...spec.audiences.map((item) => ({ kind: "type" as const, item, inSpec: true })),
    ...(suggestions?.buyer_types ?? []).filter(({ label }) => !labels.has(label.toLowerCase())).map((buyer) => ({
      kind: "type" as const, inSpec: false,
      item: { id: slug(buyer.label), label: buyer.label, keywords: buyer.keywords, channel: buyer.channel,
        selected: false, why: buyer.why, strength: buyer.strength },
    })),
  ].map((criterion, index) => ({ ...criterion, index }));
  const order = (a: Criterion, b: Criterion) => strength(b.item.strength) - strength(a.item.strength) || a.index - b.index;
  const unfindable = (criterion: Criterion) => Number(criterion.kind === "type" && criterion.item.channel === "other");
  lists.sort(order);
  types.sort((a, b) => unfindable(a) - unfindable(b) || order(a, b));
  return [...lists, ...types];
}

function hostOf(url: string) {
  try { return new URL(url).hostname.replace(/^www\./, ""); } catch { return url; }
}
