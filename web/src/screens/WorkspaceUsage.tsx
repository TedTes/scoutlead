import { useEffect, useState } from "react";
import type { ApiClient } from "../api/client";
import { formatAIUsd } from "../components/AICostEstimate";
import type { WorkspaceUsage as Usage } from "../types/domain";

const inputValue = (micros: number | null) => micros === null ? "" : String(micros / 1_000_000);
const inMicros = (value: string) => value === "" ? null : Math.round(Number(value) * 1_000_000);

export function WorkspaceUsage({ api }: { api: ApiClient }) {
  const [usage, setUsage] = useState<Usage | null>(null);
  const [daily, setDaily] = useState("");
  const [monthly, setMonthly] = useState("");
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    let active = true;
    void api.getWorkspaceUsage().then((data) => {
      if (!active) return;
      setUsage(data);
      setDaily(inputValue(data.daily_limit_micros));
      setMonthly(inputValue(data.monthly_limit_micros));
    }).catch((cause: unknown) => {
      if (active) setError(cause instanceof Error ? cause.message : "Could not load usage.");
    });
    return () => { active = false; };
  }, [api]);

  const save = async () => {
    setSaving(true);
    setSaved(false);
    setError("");
    try {
      setUsage(await api.saveWorkspaceSpendingLimits({
        daily_limit_micros: inMicros(daily), monthly_limit_micros: inMicros(monthly),
      }));
      setSaved(true);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not save spending limits.");
    } finally {
      setSaving(false);
    }
  };

  return (
    <section className="workspace-usage">
      <h2>AI spending and usage</h2>
      <p>Usage billed to ScoutLead’s AI providers. Personal Anthropic demo charges appear in your Anthropic account.</p>
      {error ? <p role="alert">{error}</p> : null}
      {!usage && !error ? <p role="status">Loading usage…</p> : null}
      {usage ? (
        <>
          <form className="workspace-usage-limits" onSubmit={(event) => { event.preventDefault(); void save(); }}>
            <label className="field"><span>Daily limit (USD)</span>
              <input type="number" min="0" max="100000" step="0.000001" placeholder="Default"
                value={daily} onChange={(event) => { setDaily(event.target.value); setSaved(false); }} />
            </label>
            <label className="field"><span>Monthly limit (USD)</span>
              <input type="number" min="0" max="100000" step="0.000001" placeholder="Default"
                value={monthly} onChange={(event) => { setMonthly(event.target.value); setSaved(false); }} />
            </label>
            <button className="runbtn" type="submit" disabled={saving ||
              (inMicros(daily) === usage.daily_limit_micros && inMicros(monthly) === usage.monthly_limit_micros)}>
              {saving ? "Saving…" : "Save limits"}
            </button>
            {saved ? <small role="status">Saved</small> : null}
          </form>
          <p>{formatAIUsd(usage.daily_used_micros)} today · {formatAIUsd(usage.monthly_used_micros)} this month</p>
          {usage.products.length ? (
            <table className="workspace-usage-table">
              <caption>Usage this month</caption>
              <thead><tr><th scope="col">Product</th><th scope="col">API calls</th><th scope="col">Estimated spend</th></tr></thead>
              <tbody>{usage.products.map((row) => (
                <tr key={row.product_id ?? "workspace"}><th scope="row">{row.name}</th>
                  <td>{row.calls}</td><td>{formatAIUsd(row.cost_micros)}</td></tr>
              ))}</tbody>
            </table>
          ) : <p>No workspace AI usage recorded this month.</p>}
        </>
      ) : null}
    </section>
  );
}
