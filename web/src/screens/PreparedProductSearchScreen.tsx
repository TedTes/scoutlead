import { ArrowRight, LoaderCircle } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { useAppData } from "../state/app-data";
import type { DiscoveryResult, LeadUpdateInput, PreparedProductSearch } from "../types/domain";

const DISMISSAL_REASONS = ["Wrong business type", "Outside my market", "Weak buying signal"];

function runInProgress(status?: string) {
  return status === "expanding" || status === "discovering";
}

export function PreparedProductSearchScreen({ onOpenLeads, savedRunId }: { onOpenLeads?: () => void; savedRunId?: string }) {
  const { selectedProductId, territoryApi, refreshDiscoveryRuns, refreshWorkspaceOverview } = useAppData();
  const [plan, setPlan] = useState<PreparedProductSearch>();
  const [versionId, setVersionId] = useState<string>();
  const [draft, setDraft] = useState<string>();
  const [locationInput, setGeography] = useState<string>();
  const [reviewedRunId, setReviewedRunId] = useState(savedRunId);
  const [limit, setLimit] = useState<string>();
  const [criteria, setCriteria] = useState<string[]>();
  const [reload, setReload] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [results, setResults] = useState<DiscoveryResult[]>([]);
  const [reviewing, setReviewing] = useState("");
  const submitId = useRef<string>();
  const submitting = useRef(false);

  useEffect(() => {
    if (!selectedProductId) return;
    let active = true;
    let timer: number | undefined;
    const read = async () => {
      try {
        let response = await territoryApi.getPreparedProductSearch(selectedProductId, versionId, reviewedRunId);
        if (!active) return;
        if (response.status === "not_requested" && !versionId && !reviewedRunId) {
          response = await territoryApi.prepareProductSearch(selectedProductId);
        }
        if (!active) return;
        setPlan(response);
        if (response.prompt) setDraft((current) => current ?? response.prompt ?? "");
        if (response.status === "pending" || runInProgress(response.latest_run?.status)) {
          timer = window.setTimeout(() => void read(), 2500);
        }
      } catch {
        if (active) setError("Couldn’t load the search plan.");
      }
    };
    void read();
    return () => { active = false; window.clearTimeout(timer); };
  }, [reload, reviewedRunId, selectedProductId, territoryApi, versionId]);

  const runId = plan?.latest_run?.id;
  const runStatus = plan?.latest_run?.status;
  const progress = plan?.latest_run?.progress;
  const matched = progress?.matched;
  const running = runInProgress(runStatus);

  useEffect(() => {
    if (!runId || !(matched || runStatus === "completed")) return;
    let active = true;
    void territoryApi.getResults(runId).then(
      (leads) => { if (active) setResults(leads.slice(0, 10)); },
      () => {},
    );
    if (runStatus === "completed") void refreshWorkspaceOverview().catch(() => {});
    return () => { active = false; };
  }, [runId, runStatus, matched, territoryApi, refreshWorkspaceOverview]);

  const prompt = draft ?? "";
  const dirty = prompt.trim() !== (plan?.prompt ?? "");
  const decisions = plan?.criteria.filter(({ verifiable, effect }) => verifiable && effect !== "alternative") ?? [];
  const savedSettings = plan?.latest_run?.version_id && plan.latest_run.version_id === plan.version_id
    ? plan.latest_run : undefined;
  const geography = locationInput ?? savedSettings?.geography ?? "";
  const selected = criteria ?? savedSettings?.enforced_criteria ?? decisions.map(({ id }) => id);
  const resultLimit = limit ?? String(savedSettings?.result_limit ?? plan?.result_limit ?? 25);
  const numberOfLeads = Number(resultLimit);
  const needsLocation = Boolean(plan?.requires_geography || plan?.geography_assumed);
  const ready = plan?.status === "ready" && !dirty;
  const canPrepare = prompt.trim().length >= 3 && !busy && !running &&
    (dirty || plan?.status === "failed" || plan?.status === "not_requested");
  const canRun = ready && !busy && !running && (!needsLocation || Boolean(geography.trim())) &&
    Number.isInteger(numberOfLeads) && numberOfLeads >= 1 && numberOfLeads <= 100;

  const changedInput = () => { submitId.current = undefined; };

  const prepare = async (text: string) => {
    if (text.trim().length < 3 || submitting.current || running) return;
    submitting.current = true;
    setBusy(true);
    setError("");
    try {
      const previousVersionId = plan?.status === "ready" ? plan.version_id ?? undefined : undefined;
      const response = await territoryApi.prepareProductSearch(selectedProductId, text.trim(), previousVersionId);
      setPlan(response);
      setVersionId(response.version_id ?? undefined);
      setReviewedRunId(undefined);
      setDraft(text.trim());
      setGeography("");
      setLimit(undefined);
      setCriteria(undefined);
      changedInput();
      setReload((value) => value + 1);
    } catch {
      setError("Couldn’t prepare this search. Try again.");
    } finally {
      submitting.current = false;
      setBusy(false);
    }
  };

  const retry = async () => {
    if ((dirty || plan?.status === "failed") && prompt.trim().length >= 3 && !running) {
      await prepare(prompt);
      return;
    }
    setError("");
    setVersionId(undefined);
    setReload((value) => value + 1);
    if (plan?.status === "failed") {
      try {
        const response = await territoryApi.prepareProductSearch(selectedProductId);
        setPlan(response);
        setVersionId(response.version_id ?? undefined);
      } catch {
        setError("Couldn’t prepare this search. Try again.");
      }
    }
  };

  const run = async (searchLimit = numberOfLeads) => {
    if (!canRun || !plan?.version_id || submitting.current) return;
    submitting.current = true;
    setBusy(true);
    setError("");
    submitId.current ??= crypto.randomUUID();
    try {
      const created = await territoryApi.runPreparedProductSearch(selectedProductId, {
        version_id: plan.version_id,
        request_id: submitId.current,
        geography: geography.trim() || undefined,
        result_limit: searchLimit,
        enforced_criteria: selected,
      });
      submitId.current = undefined;
      setResults([]);
      setReviewedRunId(created.id);
      setPlan((current) => current && { ...current, latest_run: created });
      setReload((value) => value + 1);
      void refreshDiscoveryRuns().catch(() => {});
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Couldn’t start the search.");
    } finally {
      submitting.current = false;
      setBusy(false);
    }
  };

  const review = async (leadId: string, update: LeadUpdateInput) => {
    if (reviewing) return;
    setReviewing(leadId);
    setError("");
    try {
      const lead = await territoryApi.updateLead(leadId, update);
      setResults((current) => current.map((item) => item.id === leadId ? lead : item));
      if (update.review_status) void refreshWorkspaceOverview().catch(() => {});
      if (update.review_note) setReload((value) => value + 1);
    } catch {
      setError("Couldn’t save this review. Try again.");
    } finally {
      setReviewing("");
    }
  };

  const zeroResults = runStatus === "completed" && matched === 0;
  const emptyMessage = progress?.found === 0
    ? "The connected sources returned no businesses. Try broadening the location or business type."
    : progress?.checked === 0
      ? "These businesses are already in your leads. Try a nearby market or a different audience."
      : progress?.unverified
        ? `No new matches. For ${progress.unverified} of ${progress.checked} businesses, the sources couldn’t verify the required filters. Try relaxing a filter.`
        : `Checked ${progress?.checked} businesses and found no new matches. Try relaxing a filter or widening the search.`;
  const refinement = plan?.latest_run?.refinement;

  return <section className="audience-setup-screen audience-compact-screen">
    <form className="audience-compact-form audience-product-search" onSubmit={(event) => {
      event.preventDefault();
      if (canPrepare) void prepare(prompt);
      else void run();
    }}>
      <div className="audience-compact-card">
        <div className="audience-compact-section audience-product-draft">
          <label className="field">
            <span>Who are you looking for?</span>
            <textarea value={prompt} maxLength={1500} rows={2} disabled={busy || running}
              placeholder="Describe the businesses you want to find"
              onChange={(event) => setDraft(event.target.value)}
              onKeyDown={(event) => {
                if (event.key !== "Enter" || event.shiftKey || event.nativeEvent.isComposing || !canPrepare) return;
                event.preventDefault();
                void prepare(prompt);
              }} />
          </label>
          {error ? <div className="audience-criteria-retry">
            <p className="audience-row-error" role="alert">{error}</p>
            <button type="button" className="secondary" onClick={() => void retry()}>Try again</button>
          </div> : null}
          {!error && (!plan || plan.status === "pending" || busy) ? (
            <p className="audience-row-status" role="status">
              <LoaderCircle className="sl-spin" size={14} /> Preparing search…
            </p>
          ) : null}
          {plan?.status === "failed" && !error ? <div className="audience-criteria-retry">
            <p className="audience-row-error">The search couldn’t be prepared.</p>
            <button type="button" className="secondary" disabled={busy} onClick={() => void retry()}>Try again</button>
          </div> : null}
          {!dirty && plan?.status === "blocked" ? (
            <p className="audience-row-status">{plan.unavailable_filters?.length
              ? `The connected sources can’t verify ${plan.unavailable_filters.slice(0, 2).join(" or ")}. Refine the prompt to continue.`
              : "The connected sources can’t run this search. Try changing the prompt."}</p>
          ) : null}
          {ready ? <>
            {plan.target && plan.target !== prompt ? <p className="audience-plan-target">{plan.target}</p> : null}
            {plan.sources.length ? <p className="audience-row-status">
              {[geography || plan.geography, ...plan.sources].filter(Boolean).join(" · ")}
            </p> : null}
            {needsLocation ? <label className="field">
              <span>{plan.geography_assumed ? "Confirm city or region" : "City or region"}</span>
              <input required maxLength={120} value={geography} placeholder={plan.geography ?? undefined}
                disabled={running} onChange={(event) => { changedInput(); setGeography(event.target.value); }} />
              {plan.geography_assumed && plan.geography && !geography ? <button className="secondary" type="button"
                onClick={() => { changedInput(); setGeography(plan.geography ?? ""); }}>Use {plan.geography}</button> : null}
            </label> : null}
            {decisions.length ? <p className="audience-row-status">
              {decisions.filter(({ id }) => selected.includes(id)).map(({ label, effect }) =>
                effect === "excluded" ? `Exclude ${label}` : label).join(" · ")}
            </p> : null}
            <details className="audience-plan-options">
              <summary>{resultLimit} leads maximum{decisions.length ? " · Edit filters" : " · Edit limit"}</summary>
              <div className="audience-draft-selection">
                <label className="field"><span>Maximum leads</span>
                  <input type="number" min={1} max={100} value={resultLimit} disabled={running}
                    onChange={(event) => { changedInput(); setLimit(event.target.value); }} />
                </label>
              </div>
              {decisions.length ? <fieldset className="audience-plan-criteria">
                <legend>Filters to apply</legend>
                {decisions.map(({ id, effect, label }) => <label key={id}>
                  <input type="checkbox" checked={selected.includes(id)} disabled={running} onChange={(event) => {
                    changedInput();
                    setCriteria(event.target.checked ? [...selected, id] : selected.filter((value) => value !== id));
                  }} />
                  <span>{effect === "excluded" ? "Exclude · " : ""}{label}</span>
                </label>)}
              </fieldset> : null}
            </details>
            {(plan.audience_options?.length ?? 0) > 0 && !running ? <details className="audience-plan-options">
              <summary>Explore another audience</summary>
              <div className="audience-trade-chips">
                {plan.audience_options?.map((option, index) => <button className="secondary" key={index}
                  type="button" onClick={() => setDraft(option)}>{option}</button>)}
              </div>
            </details> : null}
          </> : null}
        </div>
      </div>

      <footer className="audience-compact-footer">
        <div className="audience-footer-source" aria-live="polite">
          {running ? <>
            <strong>{progress?.stage === "checking" ? "Checking businesses" :
              progress?.stage === "finding" ? "Finding businesses" : "Search queued"}</strong>
            {progress ? <span>{progress.found ?? 0} found · {progress.checked ?? 0} checked · {matched ?? 0} matched</span> : null}
            {plan?.latest_run?.resume_at ? <span>Waiting for the Google Places quota to reset.</span> : null}
          </> : ready ? <>
            {plan.google_requests_today != null ? <span>
              Google Places · {plan.google_requests_today} requests left today · {plan.google_requests_month} this month
            </span> : null}
            {plan.provider_costs?.map((cost) => <span key={cost}>{cost}</span>)}
          </> : null}
          {runStatus === "failed" ? <span>The search couldn’t finish. You can try again.</span> : null}
        </div>
        <div className="audience-footer-submit"><div>
          {dirty || plan?.status === "not_requested" ? <button type="submit" className="runbtn audience-create-button" disabled={!canPrepare}>
            Review search <ArrowRight size={15} />
          </button> : <>
            {(plan?.audience_options?.length ?? 0) > 0 && numberOfLeads > 5 ? (
              <button type="button" className="secondary" disabled={!canRun}
                onClick={() => { changedInput(); void run(5); }}>Run sample · up to 5</button>
            ) : null}
            <button type="submit" className="runbtn audience-create-button" disabled={!canRun}>
              Run <ArrowRight size={15} />
            </button>
          </>}
        </div></div>
      </footer>

      {zeroResults || results.length || refinement ? <div className="audience-compact-card">
        <div className="audience-compact-section audience-product-draft">
          {zeroResults ? <p role="status">{emptyMessage}</p> : null}
          {results.length ? <>
            <header className="audience-search-review-header">
              <h2>Review leads</h2>
              {onOpenLeads ? <button type="button" className="secondary" onClick={onOpenLeads}>View leads</button> : null}
            </header>
            <ul className="audience-search-review">
              {results.map((lead) => {
                const supported = lead.buyer_match?.filter(({ status }) => status === "verified") ?? [];
                return <li key={lead.id}>
                  <div><strong>{lead.company_name}</strong>
                    <p>{supported.map(({ label }) => label).slice(0, 2).join(" · ") ||
                      lead.geography || lead.source.replace(/_/g, " ")}</p>
                  </div>
                  <div className="audience-trade-chips">
                    {lead.review_status === "not_fit" ? (
                      lead.review_note ? <span>{lead.review_note}</span> : DISMISSAL_REASONS.map((reason) =>
                        <button type="button" className="secondary" key={reason} disabled={Boolean(reviewing)}
                          onClick={() => void review(lead.id, { review_note: reason })}>{reason}</button>)
                    ) : lead.shortlisted_at ? <span>Shortlisted</span> : <>
                      <button type="button" className="secondary" disabled={Boolean(reviewing)}
                        onClick={() => void review(lead.id, { review_status: "not_fit", shortlisted: false })}>Dismiss</button>
                      <button type="button" className="secondary" disabled={Boolean(reviewing)}
                        onClick={() => void review(lead.id, { review_status: "good_fit", shortlisted: true })}>Shortlist</button>
                    </>}
                  </div>
                </li>;
              })}
            </ul>
          </> : null}
          {refinement ? <button type="button" className="secondary" disabled={running}
            onClick={() => setDraft(`${prompt}\n${refinement}`)}>{refinement}</button> : null}
        </div>
      </div> : null}
    </form>
  </section>;
}
