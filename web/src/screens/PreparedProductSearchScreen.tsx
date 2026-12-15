import { ArrowRight, LoaderCircle } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { useAppData } from "../state/app-data";
import type { PreparedProductSearch } from "../types/domain";

function runInProgress(status?: string) {
  return status === "expanding" || status === "discovering";
}

export function PreparedProductSearchScreen({ onOpenLeads }: { onOpenLeads?: () => void }) {
  const { selectedProductId, territoryApi } = useAppData();
  const [plan, setPlan] = useState<PreparedProductSearch>();
  const [geography, setGeography] = useState("");
  const [limit, setLimit] = useState("25");
  const [criteria, setCriteria] = useState<Record<string, string[]>>({});
  const [reload, setReload] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [resultCount, setResultCount] = useState<number>();
  const submitId = useRef<string>();
  const submitting = useRef(false);

  useEffect(() => {
    if (!selectedProductId) return;
    let active = true;
    let timer: number | undefined;
    const read = async () => {
      try {
        let response = await territoryApi.getPreparedProductSearch(selectedProductId);
        if (!active) return;
        if (response.status === "not_requested") response = await territoryApi.prepareProductSearch(selectedProductId);
        if (!active) return;
        setPlan(response);
        if (response.status === "pending" || runInProgress(response.latest_run?.status)) {
          timer = window.setTimeout(() => void read(), 2500);
        }
      } catch {
        if (active) setError("Couldn’t load the search plan.");
      }
    };
    void read();
    return () => { active = false; window.clearTimeout(timer); };
  }, [reload, selectedProductId, territoryApi]);

  const runId = plan?.latest_run?.id;
  const runStatus = plan?.latest_run?.status;
  useEffect(() => {
    if (!runId || runStatus !== "completed") return;
    let active = true;
    void territoryApi.getResults(runId).then(
      (results) => { if (active) setResultCount(results.length); },
      () => {},
    );
    return () => { active = false; };
  }, [runId, runStatus, territoryApi]);

  const version = plan?.version_id;
  const selectedCriteria = version ? criteria[version] ?? [] : [];
  const decisions = plan?.criteria.filter(({ verifiable, effect }) => verifiable && effect !== "alternative") ?? [];
  const unverified = plan?.criteria.filter(({ verifiable }) => !verifiable) ?? [];
  const numberOfLeads = Number(limit);
  const canRun = plan?.status === "ready" && Boolean(version) && !busy && !runInProgress(runStatus) &&
    (!plan.requires_geography || Boolean(geography.trim())) && Number.isInteger(numberOfLeads) &&
    numberOfLeads >= 1 && numberOfLeads <= 100;

  const retry = async () => {
    setBusy(true);
    setError("");
    try {
      setPlan(await territoryApi.prepareProductSearch(selectedProductId));
      setReload((value) => value + 1);
    } catch {
      setError("Couldn’t start preparing the search plan.");
    } finally {
      setBusy(false);
    }
  };

  const run = async () => {
    if (!canRun || !version || submitting.current) return;
    submitting.current = true;
    setBusy(true);
    setError("");
    submitId.current ??= crypto.randomUUID();
    try {
      const created = await territoryApi.runPreparedProductSearch(selectedProductId, {
        version_id: version,
        request_id: submitId.current,
        geography: geography.trim() || undefined,
        result_limit: numberOfLeads,
        enforced_criteria: selectedCriteria,
      });
      submitId.current = undefined;
      setResultCount(undefined);
      setPlan((current) => current && { ...current, latest_run: created });
      setReload((value) => value + 1);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Couldn’t start the search.");
    } finally {
      submitting.current = false;
      setBusy(false);
    }
  };

  return <section className="audience-setup-screen audience-compact-screen">
    <form className="audience-compact-form audience-product-search" onSubmit={(event) => { event.preventDefault(); void run(); }}>
      <div className="audience-compact-card">
        <div className="audience-compact-section audience-product-draft">
          {error ? <div className="audience-criteria-retry">
            <p className="audience-row-error" role="alert">{error}</p>
            {!plan || runInProgress(runStatus) || plan.status === "pending" ? <button type="button" className="secondary" onClick={() => {
              setError(""); setReload((value) => value + 1);
            }}>Try again</button> : null}
          </div> : null}
          {!error && (!plan || plan.status === "pending" || plan.status === "not_requested") ? (
            <p className="audience-row-status" role="status"><LoaderCircle className="sl-spin" size={14} /> Preparing search plan…</p>
          ) : null}
          {plan?.status === "failed" ? <div className="audience-criteria-retry">
            <p className="audience-row-error" role="alert">The search plan couldn’t be prepared.</p>
            <button type="button" className="secondary" disabled={busy} onClick={() => void retry()}>Try again</button>
          </div> : null}
          {plan?.target ? <p className="audience-plan-target">{plan.target}</p> : null}
          {plan?.sources.length ? <p className="audience-row-status">{[plan.geography, ...plan.sources].filter(Boolean).join(" · ")}</p> : null}
          {plan?.status === "blocked" ? (
            <p className="audience-row-status">No connected discovery source can run this plan.</p>
          ) : null}
          {plan?.status === "ready" ? <>
            <div className="audience-draft-selection">
              {plan.requires_geography ? <label className="field"><span>City or region</span>
                <input required maxLength={120} value={geography} onChange={(event) => {
                  submitId.current = undefined; setGeography(event.target.value);
                }} />
              </label> : null}
              <label className="field"><span>Maximum leads</span>
                <input required type="number" min={1} max={100} value={limit} onChange={(event) => {
                  submitId.current = undefined; setLimit(event.target.value);
                }} />
              </label>
            </div>
            {decisions.length ? <fieldset className="audience-plan-criteria">
              <legend>Filters to enforce</legend>
              {decisions.map((criterion) => <label key={criterion.id}>
                <input type="checkbox" checked={selectedCriteria.includes(criterion.id)} onChange={(event) => {
                  if (!version) return;
                  submitId.current = undefined;
                  const checked = event.target.checked;
                  setCriteria((current) => ({ ...current, [version]: checked
                    ? [...(current[version] ?? []), criterion.id]
                    : (current[version] ?? []).filter((id) => id !== criterion.id) }));
                }} />
                <span>{criterion.effect === "excluded" ? "Exclude · " : "Require · "}{criterion.label}</span>
              </label>)}
            </fieldset> : null}
          </> : null}
          {unverified.length ? <details className="audience-draft-unavailable">
            <summary>Criteria that need more evidence</summary>
            <ul>{unverified.map(({ id, label, evidence_needed }) => <li key={id}>{label} · {evidence_needed}</li>)}</ul>
          </details> : null}
        </div>
      </div>
      {plan?.status === "ready" || plan?.status === "blocked" ? <footer className="audience-compact-footer">
        <div className="audience-footer-source" aria-live="polite">
          {runInProgress(runStatus) ? "Searching configured sources…" : runStatus === "failed"
            ? "The search couldn’t be completed. You can try again."
            : runStatus === "completed" && resultCount !== undefined
              ? `${resultCount} ${resultCount === 1 ? "lead" : "leads"} found in the latest search.` : null}
        </div>
        <div className="audience-footer-submit"><div>
          {runStatus === "completed" && onOpenLeads ? <button type="button" className="secondary" onClick={onOpenLeads}>View leads</button> : null}
          <button type="submit" className="runbtn audience-create-button" disabled={!canRun}>Run <ArrowRight size={15} /></button>
        </div></div>
      </footer> : null}
    </form>
  </section>;
}
