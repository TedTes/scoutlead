import { useState } from "react";
import type { ProductSignalSuggestions, SearchDraftIntent, UnsupportedSearchCriterion } from "../types/domain";

export function ProductSearchDraftFields({
  intent, generation, appliedDraftId, error, requesting, valid, onChange, onApply, onRequest,
}: {
  intent: SearchDraftIntent;
  generation?: ProductSignalSuggestions;
  appliedDraftId?: string;
  error: string;
  requesting: boolean;
  valid: boolean;
  onChange: (value: SearchDraftIntent) => void;
  onApply: (value: ProductSignalSuggestions) => void;
  onRequest: (guidance: string) => Promise<void>;
}) {
  const [refineOpen, setRefineOpen] = useState(false);
  const [guidance, setGuidance] = useState("");
  const pending = requesting || generation?.status === "pending";
  const newDraftReady = generation?.status === "ready" && generation.draft_id !== appliedDraftId;
  const readyToSave = valid && intent.unavailable.every(({ label, evidence_needed }) => label.trim() && evidence_needed.trim());

  const updateCriterion = (index: number, patch: Partial<UnsupportedSearchCriterion>) => onChange({
    ...intent, unavailable: intent.unavailable.map((criterion, position) => position === index ? { ...criterion, ...patch } : criterion),
  });

  return (
    <section className="audience-compact-card audience-product-draft" aria-label="Product search draft">
      {intent.target ? <div className="audience-draft-heading">
        <button className="secondary" type="button" disabled={pending || !readyToSave}
          aria-expanded={refineOpen} onClick={() => setRefineOpen((current) => !current)}>
          Refine with AI
        </button>
      </div> : null}
      {refineOpen ? <div className="audience-draft-refinement">
        <label className="field"><span>What should ScoutLead look for? (optional)</span>
          <input value={guidance} maxLength={500} onChange={(event) => setGuidance(event.target.value)} />
        </label>
        <button className="secondary" type="button" disabled={pending || !readyToSave} onClick={async () => {
          await onRequest(guidance.trim());
          setRefineOpen(false);
        }}>Suggest changes</button>
      </div> : null}
      {pending ? <p className="audience-row-status" role="status">Generating search criteria…</p> : null}
      {error ? <p className="audience-row-error" role="alert">{error}</p> : null}
      {newDraftReady ? <div className="audience-draft-refinement">
        <p>{generation.target || "An updated draft is ready to review."}</p>
        <button className="secondary" type="button" onClick={() => onApply(generation)}>Use updated draft</button>
      </div> : null}
      <label className="field"><span>Who to find</span>
        <textarea rows={2} maxLength={500} value={intent.target} onChange={(event) => onChange({ ...intent, target: event.target.value })} />
      </label>
      <label className="field"><span>Data source</span>
        <select className="product-settings-input" value={intent.source ?? ""} onChange={(event) => {
          const value = event.target.value;
          onChange({ ...intent, source: value === "local_businesses" || value === "needs_source" ? value : null });
        }}>
          <option value="">Choose a source</option>
          <option value="local_businesses">Local business listings</option>
          <option value="needs_source">Needs a data source</option>
        </select>
      </label>
      {intent.source === "needs_source" ? <label className="field">
        <span>Source needed</span>
        <input value={intent.source_label ?? ""} maxLength={120}
          onChange={(event) => onChange({ ...intent, source_label: event.target.value || null })} />
      </label> : null}
      {intent.unavailable.length ? <section className="audience-draft-unavailable" aria-label="Criteria needing a data source">
        <h3>Needs a data source</h3>
        {intent.unavailable.map((criterion, index) => (
          <details key={index}>
            <summary><span>{criterion.effect === "exclude" ? "Exclude" : "Include"}</span> {criterion.label || "Untitled criterion"}</summary>
            <div className="audience-draft-criterion">
              <label className="field"><span>Use this criterion to</span>
                <select value={criterion.effect} onChange={(event) => updateCriterion(index, {
                  effect: event.target.value === "exclude" ? "exclude" : "include",
                })}>
                  <option value="include">Include businesses</option>
                  <option value="exclude">Exclude businesses</option>
                </select>
              </label>
              <label className="field"><span>Criterion</span><input value={criterion.label} maxLength={240}
                onChange={(event) => updateCriterion(index, { label: event.target.value })} /></label>
              <label className="field"><span>Evidence needed</span><input value={criterion.evidence_needed} maxLength={240}
                onChange={(event) => updateCriterion(index, { evidence_needed: event.target.value })} /></label>
              <button className="secondary" type="button" onClick={() => onChange({
                ...intent, unavailable: intent.unavailable.filter((_, position) => position !== index),
              })}>Remove criterion</button>
            </div>
          </details>
        ))}
      </section> : null}
      {intent.unavailable.length < 12 ? <button className="secondary audience-draft-add" type="button" onClick={() => onChange({
        ...intent, unavailable: [...intent.unavailable, { effect: "include", label: "", evidence_needed: "" }],
      })}>Add criterion that needs a source</button> : null}
    </section>
  );
}
