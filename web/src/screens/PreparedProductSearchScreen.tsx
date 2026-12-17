import { ArrowRight, ArrowUp, LoaderCircle } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { useAppData } from "../state/app-data";
import type { DiscoveryResult, LeadUpdateInput, PreparedProductSearch, SearchChat, SearchScopeAnswers, SearchScopeSelection } from "../types/domain";
import { SearchScopeFields, suggestedSearchCountry } from "./SearchScopeFields";

const DISMISSAL_REASONS = ["Wrong business type", "Outside my market", "Weak buying signal"];

function runInProgress(status?: string) {
  return status === "expanding" || status === "discovering";
}

export function PreparedProductSearchScreen({
  onOpenLeads, savedRunId, savedChatId, onSearchChatChange,
}: {
  onOpenLeads?: () => void;
  savedRunId?: string;
  savedChatId?: string;
  onSearchChatChange?: () => void;
}) {
  const { selectedProductId, selectedProduct, territoryApi, refreshDiscoveryRuns, refreshWorkspaceOverview } = useAppData();
  const [plan, setPlan] = useState<PreparedProductSearch>();
  const [chat, setChat] = useState<SearchChat>();
  const [chatId, setChatId] = useState(savedChatId);
  const [reviewedRunId, setReviewedRunId] = useState(savedRunId);
  const [viewingRunId, setViewingRunId] = useState<string>();
  const [draft, setDraft] = useState("");
  const [pendingMessage, setPendingMessage] = useState("");
  const [locationInput, setGeography] = useState<string>();
  const [scopeInput, setScopeInput] = useState<SearchScopeSelection>();
  const [scopeAnswers, setScopeAnswers] = useState<SearchScopeAnswers>({});
  const [criteria, setCriteria] = useState<string[]>();
  const [requirementInput, setRequirementInput] = useState<{ version: string | null; released: string[] }>();
  const [reload, setReload] = useState(0);
  const [busy, setBusy] = useState(false);
  const [stopping, setStopping] = useState(false);
  const [error, setError] = useState("");
  const [results, setResults] = useState<DiscoveryResult[]>([]);
  const [reviewing, setReviewing] = useState("");
  const [savingDefault, setSavingDefault] = useState(false);
  const [defaultSaved, setDefaultSaved] = useState(false);
  const submitId = useRef<string>();
  const submitting = useRef(false);
  const newChatId = useRef<string>();
  const openingRequestId = useRef<string>();
  const messageRequest = useRef<{ text: string; id: string }>();
  const chatEnd = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!selectedProductId || chatId || reviewedRunId) return;
    let active = true;
    newChatId.current ??= crypto.randomUUID();
    openingRequestId.current ??= crypto.randomUUID();
    void territoryApi.sendSearchChatMessage(selectedProductId, newChatId.current, openingRequestId.current).then(
      (conversation) => {
        if (!active) return;
        setChat(conversation);
        setPlan(conversation.plan);
        setChatId(conversation.id);
      },
      () => { if (active) setError("Couldn’t prepare a suggestion for this product."); },
    );
    return () => { active = false; };
  }, [chatId, reviewedRunId, reload, selectedProductId, territoryApi]);

  useEffect(() => {
    if (!selectedProductId || (!chatId && !reviewedRunId)) return;
    let active = true;
    let timer: number | undefined;
    const read = async () => {
      try {
        const conversation = chatId ? await territoryApi.getSearchChat(selectedProductId, chatId) : undefined;
        const response = conversation?.plan ??
          await territoryApi.getPreparedProductSearch(selectedProductId, undefined, reviewedRunId);
        if (!active) return;
        if (conversation) setChat(conversation);
        setPlan(response);
        const turns = conversation?.turns ?? [];
        if (turns[turns.length - 1]?.status === "pending" || response.status === "pending" ||
            runInProgress(response.latest_run?.status)) {
          timer = window.setTimeout(() => void read(), 2500);
        }
      } catch {
        if (active) setError("Couldn’t load this search chat.");
      }
    };
    void read();
    return () => { active = false; window.clearTimeout(timer); };
  }, [chatId, reload, reviewedRunId, selectedProductId, territoryApi]);

  const lastTurn = chat?.turns[chat.turns.length - 1];
  useEffect(() => {
    if (!plan?.scope && (lastTurn?.id || pendingMessage)) {
      chatEnd.current?.scrollIntoView({ block: "nearest" });
    }
  }, [lastTurn?.id, lastTurn?.status, pendingMessage, plan?.scope]);

  const runId = plan?.latest_run?.id;
  const runStatus = plan?.latest_run?.status;
  const progress = plan?.latest_run?.progress;
  const matched = progress?.matched;
  const running = runInProgress(runStatus);

  useEffect(() => {
    const id = viewingRunId ?? runId;
    if (!id || (!viewingRunId && !(matched || runStatus === "completed"))) return;
    let active = true;
    void territoryApi.getResults(id).then(
      (leads) => { if (active) setResults(leads.slice(0, 10)); },
      () => { if (active) setError("Couldn’t load the leads for this search."); },
    );
    if (!viewingRunId && runStatus === "completed") void refreshWorkspaceOverview().catch(() => {});
    return () => { active = false; };
  }, [viewingRunId, runId, runStatus, matched, territoryApi, refreshWorkspaceOverview]);

  const decisions = plan?.criteria.filter(({ verifiable }) => verifiable) ?? [];
  const savedSettings = plan?.latest_run?.version_id && plan.latest_run.version_id === plan.version_id
    ? plan.latest_run : undefined;
  const planScope = plan?.scope;
  const baseScope = savedSettings?.scope ?? planScope?.selection;
  const geography = locationInput ?? (baseScope?.city_ids.length ? "" : savedSettings?.geography ??
    (planScope && !plan?.geography_assumed ? plan?.geography : undefined)) ?? "";
  const draftScope = scopeInput ?? (baseScope && {
    ...baseScope,
    country_code: baseScope.country_code ?? suggestedSearchCountry(geography),
  });
  const chosenAudiences = planScope?.audiences.filter(({ id }) => draftScope?.audience_ids.includes(id)) ?? [];
  const scope = planScope && {
    ...planScope,
    requires_market: chosenAudiences.length
      ? chosenAudiences.some(({ requires_market }) => requires_market) : planScope.requires_market,
    rating: chosenAudiences.length && !chosenAudiences.some(({ offers_google_rating }) => offers_google_rating)
      ? null : planScope.rating,
  };
  const scopeValue = draftScope && (scope?.rating ? draftScope : { ...draftScope, rating: null, rating_direction: null });
  const selected = criteria ?? savedSettings?.enforced_criteria ??
    decisions.filter(({ effect }) => effect !== "alternative").map(({ id }) => id);
  const numberOfLeads = savedSettings?.result_limit ?? plan?.result_limit ?? 25;
  const needsLocation = Boolean((scope?.requires_market ?? plan?.requires_geography) || plan?.geography_assumed);
  const requirements = plan?.unavailable_requirements ?? [];
  const releasedRequirements = requirementInput && requirementInput.version === plan?.version_id
    ? requirementInput.released : savedSettings?.released_requirements ?? [];
  const ready = plan !== undefined && (plan.status === "ready" ||
    (plan.can_run_with_scope_changes === true && requirements.length > 0 &&
      requirements.every(({ id }) => releasedRequirements.includes(id))));
  const waiting = lastTurn?.status === "pending" || plan?.status === "pending";
  const opening = !chatId && !reviewedRunId && !error;
  const canSend = !busy && !waiting && !opening;
  const questions = scope?.questions ?? [];
  const answerFields = questions.filter(({ field }) => field !== "market" &&
    !(field === "audience" && scope?.audiences.length) && !(field === "offer" && scope?.offers.length));
  const hasMarket = Boolean(geography.trim() || scopeValue?.city_ids.length);
  const hasAudienceSource = chosenAudiences.every(({ has_source }) => has_source !== false);
  const collectingDetails = (plan?.status === "clarifying" || plan?.status === "blocked") && questions.length > 0;
  const validRating = scopeValue?.rating == null ||
    (Number.isFinite(scopeValue.rating) && scopeValue.rating >= 0 && scopeValue.rating <= 5);
  const validScope = !scope || Boolean(scopeValue &&
    (!scope.offers.length || scopeValue.offer_ids.length) && (!scope.audiences.length || scopeValue.audience_ids.length) &&
    validRating);
  const canRun = ready && !busy && !running && validScope && hasAudienceSource &&
    (!needsLocation || hasMarket) &&
    Number.isInteger(numberOfLeads) && numberOfLeads >= 1 && numberOfLeads <= 100;

  const changedInput = () => { submitId.current = undefined; setDefaultSaved(false); };

  const send = async (text = draft, confirmScope = false) => {
    const message = text.trim();
    if (!message || !canSend || submitting.current) return;
    submitting.current = true;
    setBusy(true);
    setError("");
    setPendingMessage(message);
    newChatId.current ??= crypto.randomUUID();
    const id = chatId ?? newChatId.current;
    if (messageRequest.current?.text !== message) {
      messageRequest.current = { text: message, id: crypto.randomUUID() };
    }
    try {
      const response = await territoryApi.sendSearchChatMessage(selectedProductId, id, messageRequest.current.id, message,
        plan?.version_id && scopeValue && validRating
          ? { version_id: plan.version_id, scope: scopeValue, geography: geography.trim() || undefined,
              confirm_scope: confirmScope || undefined }
          : undefined);
      setChat(response);
      setPlan(response.plan);
      setChatId(response.id);
      setReviewedRunId(undefined);
      setViewingRunId(undefined);
      setLocationAndFilters();
      setDraft("");
      messageRequest.current = undefined;
      setReload((value) => value + 1);
      onSearchChatChange?.();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Couldn’t send the message.");
    } finally {
      setPendingMessage("");
      submitting.current = false;
      setBusy(false);
    }
  };

  function setLocationAndFilters() {
    setGeography(undefined);
    setScopeInput(undefined);
    setScopeAnswers({});
    setCriteria(undefined);
    changedInput();
  }

  const rememberLocation = async (location: string | null) => {
    setSavingDefault(true);
    try {
      const saved = await territoryApi.saveSearchChatLocation(selectedProductId, location);
      setChat((current) => current ? { ...current, default_location: saved.location } : current);
    } catch {
      setError("Couldn’t save the product’s location preference.");
    } finally {
      setSavingDefault(false);
    }
  };

  const saveDefaultScope = async () => {
    if (!scopeValue || !plan?.version_id) return;
    setSavingDefault(true);
    setError("");
    try {
      await territoryApi.saveSearchChatScope(selectedProductId, plan.version_id, scopeValue, geography.trim() || null);
      setDefaultSaved(true);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Couldn’t save the product’s search scope.");
    } finally {
      setSavingDefault(false);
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
        released_requirements: releasedRequirements,
        scope: scopeValue,
      });
      submitId.current = undefined;
      setResults([]);
      setReviewedRunId(created.id);
      setViewingRunId(undefined);
      setPlan((current) => current && { ...current, latest_run: created });
      setReload((value) => value + 1);
      if (chatId) onSearchChatChange?.();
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

  const confirmedLocation = geography || (plan?.geography_assumed ? "" : plan?.geography) || "";
  const showPlan = ready || running || plan?.status === "blocked" || collectingDetails;
  const showStarter = showPlan && lastTurn?.message === null && lastTurn.id === plan?.version_id;
  const filterChoices = decisions.length ? <fieldset className="audience-plan-criteria">
    <legend>Filters to apply</legend>
    {decisions.map(({ id, effect, label }) => <label key={id}>
      <input type="checkbox" checked={selected.includes(id)} disabled={running} onChange={(event) => {
        changedInput();
        setCriteria(event.target.checked ? [...selected, id] : selected.filter((value) => value !== id));
      }} />
      <span>{effect === "excluded" ? "Exclude · " : ""}{label}</span>
    </label>)}
  </fieldset> : null;

  return <section className="audience-setup-screen audience-compact-screen search-chat-screen">
    <div className="audience-compact-form audience-product-search search-chat">
      {!chatId && !reviewedRunId && !pendingMessage ? <div className="search-chat-empty">
        <h1>Find leads{selectedProduct ? ` for ${selectedProduct.product_name}` : ""}</h1>
      </div> : null}
      {error ? <div className="audience-criteria-retry">
        <p className="audience-row-error" role="alert">{error}</p>
        <button type="button" className="secondary" onClick={() => {
          setError("");
          setReload((value) => value + 1);
        }}>{chatId || reviewedRunId ? "Refresh chat" : "Try again"}</button>
      </div> : null}
      {showPlan ? <div className="audience-compact-card">
        <div className="audience-compact-section audience-product-draft">
          {scope ? <h2 className="audience-plan-target">Search scope</h2> :
            plan?.target ? <p className="audience-plan-target">{plan.target}</p> : null}
          {plan?.sources.length ? <p className="audience-row-status">
            {[geography || plan.geography, ...plan.sources].filter(Boolean).join(" · ")}
          </p> : null}
          {scope && scopeValue ? <SearchScopeFields scope={scope} value={scopeValue} geography={geography}
            answers={scopeAnswers} disabled={running || savingDefault || busy}
            onChange={(next) => { changedInput(); setScopeInput(next); }}
            onGeography={(next) => { changedInput(); setGeography(next); }}
            onAnswer={(field, next) => setScopeAnswers((current) => ({ ...current, [field]: next }))} /> : null}
          {!collectingDetails && requirements.length ? <fieldset className="audience-plan-criteria search-scope-unverified">
            <legend>Which evidence is required?</legend>
            {requirements.map((requirement) => <label key={requirement.id}>
              <input type="checkbox" checked={!releasedRequirements.includes(requirement.id)} disabled={running}
                onChange={(event) => {
                  changedInput();
                  setRequirementInput({
                    version: plan?.version_id ?? null,
                    released: event.target.checked ? releasedRequirements.filter((id) => id !== requirement.id)
                      : [...releasedRequirements, requirement.id],
                  });
                }} />
              <span>{requirement.excluded ? "Exclude · " : ""}{requirement.label}
                <small>Needs evidence · {requirement.evidence_needed}</small>
              </span>
            </label>)}
            {plan?.can_run_with_scope_changes ? <p>Clear any requirement you’re willing to relax for this search.</p> : null}
          </fieldset> : null}
          {!collectingDetails && plan?.status === "blocked" && !plan.can_run_with_scope_changes ? (
            <p className="audience-row-status" role="status">The connected sources can’t run this search.</p>
          ) : null}
          {plan?.suggested_sources?.length ? <details className="audience-plan-options">
            <summary>Suggested data sources</summary>
            <ul>{plan.suggested_sources.map(({ label, evidence }) => (
              <li key={`${label}-${evidence}`}><strong>{label}</strong> · {evidence}</li>
            ))}</ul>
          </details> : null}
          {ready && !hasAudienceSource ? <p className="audience-row-status">
            Choose an audience with a connected source to run this search.
          </p> : null}
          {ready ? <>
            {!scope && needsLocation ? <label className="field">
              <span>{plan.geography_assumed ? "Confirm city or region" : "City or region"}</span>
              <input required maxLength={120} value={geography} placeholder={plan.geography ?? undefined}
                disabled={running} onChange={(event) => { changedInput(); setGeography(event.target.value); }} />
              {plan.geography_assumed && plan.geography && !geography ? <button className="secondary" type="button"
                onClick={() => { changedInput(); setGeography(plan.geography ?? ""); }}>Use {plan.geography}</button> : null}
            </label> : null}
            {scope || showStarter ? filterChoices : decisions.length ? <p className="audience-row-status">
              {decisions.filter(({ id }) => selected.includes(id)).map(({ label, effect }) =>
                effect === "excluded" ? `Exclude ${label}` : label).join(" · ")}
            </p> : null}
            {!scope && ((!showStarter && decisions.length > 0) || (chatId && (confirmedLocation || chat?.default_location))) ? (
            <details className="audience-plan-options">
              <summary>Search options</summary>
              {chatId && confirmedLocation && confirmedLocation !== chat?.default_location ? (
                <button type="button" className="secondary" disabled={savingDefault || running}
                  onClick={() => void rememberLocation(confirmedLocation)}>Remember {confirmedLocation} for this product</button>
              ) : null}
              {chatId && chat?.default_location ? <button type="button" className="secondary" disabled={savingDefault || running}
                onClick={() => void rememberLocation(null)}>Clear saved location</button> : null}
              {!showStarter ? filterChoices : null}
            </details>) : null}
            {!scope?.audiences.length && (plan.audience_options?.length ?? 0) > 0 && !running ? <details className="audience-plan-options">
              <summary>Explore another audience</summary>
              <div className="audience-trade-chips">
                {plan.audience_options?.map((option, index) => <button className="secondary" key={index}
                  type="button" onClick={() => setDraft(option)}>{option}</button>)}
              </div>
            </details> : null}
          </> : null}
        </div>

        {running || ready || collectingDetails || runStatus === "failed" ? <footer className="audience-compact-footer">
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
          {runStatus === "paused" ? <span>Search stopped.</span> : null}
          {Boolean(plan?.latest_run?.source_failures) ? <span>Some sources couldn’t complete this search.</span> : null}
        </div>
        <div className="audience-footer-submit"><div>
          {collectingDetails ? <button type="button" className="runbtn audience-create-button"
            disabled={!canSend || !validScope || answerFields.some(({ field }) =>
              field !== "market" && !scopeAnswers[field]?.trim()) || (questions.some(({ field }) => field === "market") && !hasMarket)}
            onClick={() => {
              const answers = answerFields.flatMap(({ question, field }) => field === "market" ? [] :
                [`${question} ${scopeAnswers[field]?.trim() ?? ""}`]);
              if (hasMarket) answers.push(geography.trim() ? `Search market: ${geography.trim()}` : "Use the selected markets.");
              void send(answers.join("\n") || "Use the selected search scope.", !answerFields.length);
            }}>
            Update search scope <ArrowRight size={15} />
          </button> : null}
          {running && runId ? <button type="button" className="secondary" disabled={stopping} onClick={() => {
            setStopping(true);
            void territoryApi.pauseDiscoveryRun(runId)
              .then(() => setReload((current) => current + 1))
              .catch(() => setError("Couldn’t stop the search. Try again."))
              .finally(() => setStopping(false));
          }}>{stopping ? "Stopping…" : "Stop search"}</button> : ready ? <>
            {scope ? <button type="button" className="secondary" disabled={!validScope || savingDefault || running || defaultSaved}
              onClick={() => void saveDefaultScope()}>{defaultSaved ? "Default saved" : "Save as product default"}</button> : null}
            {!scope && (plan?.audience_options?.length ?? 0) > 0 && numberOfLeads > 5 ? (
              <button type="button" className="secondary" disabled={!canRun}
                onClick={() => { changedInput(); void run(5); }}>Run sample · up to 5</button>
            ) : null}
            <button type="button" className="runbtn audience-create-button" disabled={!canRun} onClick={() => void run()}>
              Run <ArrowRight size={15} />
            </button>
          </> : null}
        </div></div>
        </footer> : null}
      </div> : null}

      {(chat?.runs.length ?? 0) > 1 ? <label className="field search-chat-run-history">
        <span>Search runs</span>
        <select value={viewingRunId ?? ""} onChange={(event) => {
          setResults([]);
          setViewingRunId(event.target.value || undefined);
        }}>
          <option value="">Latest run</option>
          {chat?.runs.filter(({ id }) => id !== runId).map((run) =>
            <option key={run.id} value={run.id}>{run.name} · {new Date(run.created_at).toLocaleString()}</option>)}
        </select>
      </label> : null}
      {(!viewingRunId && zeroResults) || results.length || (!viewingRunId && refinement) ? <div className="audience-compact-card">
        <div className="audience-compact-section audience-product-draft">
          {!viewingRunId && zeroResults ? <p role="status">{emptyMessage}</p> : null}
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
                    <p>{supported.length ? supported.slice(0, 2).map(({ label, source_url }, index) => {
                      const href = source_url && /^https?:\/\//i.test(source_url) ? source_url : null;
                      return <span key={`${label}-${index}`}>{index > 0 ? " · " : ""}
                        {href ? <a href={href} target="_blank" rel="noreferrer">{label}</a> : label}
                      </span>;
                    }) : lead.geography || lead.source.replace(/_/g, " ")}</p>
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
          {!viewingRunId && refinement ? <button type="button" className="secondary" disabled={running}
            onClick={() => setDraft(refinement)}>{refinement}</button> : null}
        </div>
      </div> : null}
      <div className="search-chat-history" aria-label="Search conversation" aria-live="polite">
        {chat?.turns.map((turn) => {
          const message = turn.message;
          if (!message && turn.status === "failed" && turn.id !== lastTurn?.id) return null;
          return <div className="search-chat-turn" key={turn.id}>
            {message ? <p className="search-chat-user">{message}</p> : null}
            {turn.reply && !((showStarter || collectingDetails || plan?.status === "blocked") &&
              turn.id === lastTurn?.id && turn.id === plan?.version_id)
              ? <p className="search-chat-reply">{turn.reply}</p> : null}
            {turn.status === "failed" ? <p className="audience-row-error">
              <span role="alert">{turn.error ?? "ScoutLead couldn’t reply."}</span>{" "}
              <button type="button" className="secondary" onClick={() => {
                if (message) {
                  setDraft(message);
                } else {
                  openingRequestId.current = undefined;
                  setChatId(undefined);
                  setChat(undefined);
                  setPlan(undefined);
                  setError("");
                }
              }}>{message ? "Use this message again" : "Try again"}</button>
            </p> : null}
          </div>;
        })}
        {pendingMessage ? <p className="search-chat-user">{pendingMessage}</p> : null}
        {opening || waiting || pendingMessage || ((chatId || reviewedRunId) && !plan && !error) ? (
          <p className="audience-row-status" role="status">
            <LoaderCircle className="sl-spin" size={14} />
            {(opening || (waiting && lastTurn?.message === null)) ? "Looking at your product…" : "Preparing a reply…"}
          </p>
        ) : null}
        <div ref={chatEnd} />
      </div>
      <form className="search-chat-composer" onSubmit={(event) => { event.preventDefault(); void send(); }}>
        <textarea value={draft} rows={2} maxLength={1500} aria-label="Message ScoutLead"
          placeholder={chat ? "Refine this search or ask for a recommendation" : "Describe the customers you want to find"}
          onChange={(event) => setDraft(event.target.value)}
          onKeyDown={(event) => {
            if (event.key !== "Enter" || event.shiftKey || event.nativeEvent.isComposing) return;
            event.preventDefault();
            void send();
          }} />
        <button type="submit" className="runbtn" disabled={!canSend || !draft.trim()} aria-label="Send message"><ArrowUp size={17} /></button>
      </form>
    </div>
  </section>;
}
