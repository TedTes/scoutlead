import type { ReactNode } from "react";
import type { SearchDraftIntent, UnsupportedSearchCriterion } from "../types/domain";

export function ProductSearchDraftFields({
  intent, onChange, children, scope,
}: {
  intent: SearchDraftIntent;
  onChange: (value: SearchDraftIntent) => void;
  children?: ReactNode;
  scope?: ReactNode;
}) {
  const updateCriterion = (index: number, patch: Partial<UnsupportedSearchCriterion>) => onChange({
    ...intent, unavailable: intent.unavailable.map((criterion, position) => position === index ? { ...criterion, ...patch } : criterion),
  });

  return (
    <section className="audience-compact-section audience-product-draft" aria-label="Product filters">
      <div className="audience-draft-signals">
        {children}
        {intent.unavailable.length ? <section className="audience-draft-unavailable" aria-labelledby="audience-draft-evidence-title">
          <h2 id="audience-draft-evidence-title">Needs a data source</h2>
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
        {intent.unavailable.length < 12 ? <button className="secondary" type="button" onClick={() => onChange({
          ...intent, unavailable: [...intent.unavailable, { effect: "include", label: "", evidence_needed: "" }],
        })}>Add criterion that needs a source</button> : null}
      </div>
      <div className="audience-draft-selection">
        {scope}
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
      </div>
    </section>
  );
}
