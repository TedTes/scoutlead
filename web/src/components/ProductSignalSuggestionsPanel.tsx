import { useEffect, useState } from "react";
import type { ApiClient } from "../api/client";
import type { LeadMatchAttribute, LeadMatchRule, ProductSignalSuggestions } from "../types/domain";

export function ProductSignalSuggestionsPanel({ api, productId, catalog, onUse }: {
  api: ApiClient;
  productId: string;
  catalog: LeadMatchAttribute[];
  onUse: (include: LeadMatchRule[], exclude: LeadMatchRule[]) => void;
}) {
  const [suggestions, setSuggestions] = useState<ProductSignalSuggestions>();
  const [applied, setApplied] = useState(false);

  useEffect(() => {
    let active = true;
    let timer: number | undefined;
    const read = async () => {
      try {
        const result = await api.getProductSignalSuggestions(productId);
        if (!active) return;
        setSuggestions(result);
        if (result.status === "pending") timer = window.setTimeout(read, 2500);
      } catch {
        if (active) setSuggestions({ status: "unavailable", include: [], exclude: [] });
      }
    };
    void read();
    return () => {
      active = false;
      window.clearTimeout(timer);
    };
  }, [api, productId]);

  if (!suggestions || suggestions.status === "not_requested" || applied) return null;
  if (suggestions.status === "pending") return <p className="audience-row-status" role="status">Suggesting signals…</p>;
  if (suggestions.status === "unavailable") return <p className="audience-row-status" role="status">Signal suggestions are unavailable. Choose signals below.</p>;
  if (!suggestions.include.length && !suggestions.exclude.length) return <p className="audience-row-status" role="status">No signals were suggested. You can add your own below.</p>;

  const labels = new Map(catalog.map(({ key, label }) => [key, label]));
  const groups = [
    { label: "Include", items: suggestions.include },
    { label: "Exclude", items: suggestions.exclude },
  ];
  return (
    <section className="product-signal-suggestions" aria-label="Suggested signals">
      <strong>Suggested signals</strong>
      {groups.map(({ label, items }) => items.length ? (
        <div key={label}>
          <strong>{label}</strong>
          <ul>
            {items.map(({ rule, reason }) => (
              <li key={`${rule.attribute}-${rule.operator}-${rule.value}`}>
                <span>{ruleLabel(rule, labels.get(rule.attribute) ?? rule.attribute.replace(/_/g, " "))}</span>
                <small>{reason}</small>
              </li>
            ))}
          </ul>
        </div>
      ) : null)}
      <button className="secondary" type="button" disabled={!catalog.length} onClick={() => {
        onUse(suggestions.include.map(({ rule }) => rule), suggestions.exclude.map(({ rule }) => rule));
        setApplied(true);
      }}>Use suggestions</button>
    </section>
  );
}

function ruleLabel(rule: LeadMatchRule, label: string) {
  if (rule.operator === "present") return `${label} is known`;
  const value = typeof rule.value === "boolean" ? (rule.value ? "Yes" : "No") : rule.value;
  const operator = { equals: "=", at_least: "≥", at_most: "≤" }[rule.operator];
  return `${label} ${operator} ${value}`;
}
