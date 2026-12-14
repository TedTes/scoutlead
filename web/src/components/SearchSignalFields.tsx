import { Plus, X } from "lucide-react";
import type { AttributeLeadWorkflow, LeadMatchAttribute, LeadMatchRule } from "../types/domain";

export const emptySearchRule = (): LeadMatchRule => ({
  attribute: "", operator: "present", value: null, providers: [],
});

export function SearchSignalFields({ catalog, rules, match, onChange, excluding = false }: {
  catalog: LeadMatchAttribute[];
  rules: LeadMatchRule[];
  match?: AttributeLeadWorkflow["match"];
  onChange: (rules: LeadMatchRule[], match?: AttributeLeadWorkflow["match"]) => void;
  excluding?: boolean;
}) {
  const update = (index: number, patch: Partial<LeadMatchRule>) =>
    onChange(rules.map((rule, position) => position === index ? { ...rule, ...patch } : rule));

  return (
    <div className="search-signal-fields">
      {rules.length > 1 && match ? (
        <label className="product-settings-field">
          <span className="product-settings-label">Match</span>
          <select className="product-settings-input" value={match}
            onChange={(event) => onChange(rules, event.target.value === "any" ? "any" : "all")}>
            <option value="all">All signals</option>
            <option value="any">Any signal</option>
          </select>
        </label>
      ) : null}
      {rules.map((rule, index) => {
        const attribute = catalog.find(({ key }) => key === rule.attribute);
        const fieldName = `${excluding ? "Exclusion" : "Signal"} ${index + 1}`;
        return (
          <div className="search-signal-row" key={index}>
            <select className="product-settings-input" aria-label={fieldName} value={rule.attribute}
              onChange={(event) => update(index, { ...emptySearchRule(), attribute: event.target.value })}>
              <option value="">Choose a signal</option>
              {rule.attribute && !attribute ? <option value={rule.attribute}>{rule.attribute.replace(/_/g, " ")}</option> : null}
              {catalog.map(({ key, label }) => <option key={key} value={key}>{label}</option>)}
            </select>
            <select className="product-settings-input" aria-label={`Check for ${fieldName}`} value={rule.operator}
              disabled={!attribute} onChange={(event) => update(index, { operator: event.target.value as LeadMatchRule["operator"], value: null })}>
              <option value="present">Has a verified value</option>
              <option value="equals">Equals</option>
              {attribute?.value_type === "number" ? (
                <><option value="at_least">At least</option><option value="at_most">At most</option></>
              ) : null}
            </select>
            {attribute && rule.operator !== "present" ? attribute.value_type === "boolean" ? (
              <select className="product-settings-input" aria-label={`Value for ${fieldName}`}
                value={rule.value === null ? "" : String(rule.value)}
                onChange={(event) => update(index, { value: event.target.value === "" ? null : event.target.value === "true" })}>
                <option value="">Choose yes or no</option><option value="true">Yes</option><option value="false">No</option>
              </select>
            ) : attribute.value_type === "number" ? (
              <input className="product-settings-input" aria-label={`Value for ${fieldName}`} type="number" step="any"
                value={typeof rule.value === "number" ? rule.value : ""}
                onChange={(event) => update(index, {
                  value: Number.isFinite(event.target.valueAsNumber) ? event.target.valueAsNumber : null,
                })} />
            ) : (
              <input className="product-settings-input" aria-label={`Value for ${fieldName}`}
                value={String(rule.value ?? "")} onChange={(event) => update(index, { value: event.target.value })} />
            ) : null}
            <button className="secondary" type="button" aria-label={`Remove ${fieldName}`}
              onClick={() => onChange(rules.filter((_, position) => position !== index))}><X size={14} /></button>
          </div>
        );
      })}
      {rules.length < 12 ? (
        <button className="secondary search-signal-add" type="button" onClick={() => onChange([...rules, emptySearchRule()])}>
          <Plus size={14} /> {excluding ? "Add exclusion" : "Add signal"}
        </button>
      ) : null}
    </div>
  );
}
