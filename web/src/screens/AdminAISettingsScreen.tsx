import { useEffect, useState } from "react";
import type { ApiClient } from "../api/client";
import { formatAIUsd } from "../components/AICostEstimate";
import type { AISettings, AISettingsUpdate, AIWorkflow } from "../types/domain";

const workflows: { id: AIWorkflow; label: string }[] = [
  { id: "vetting", label: "Nightly lead vetting" },
  { id: "demo", label: "Demo builds" },
  { id: "outreach", label: "Outreach drafts" },
];

const microsPerDollar = 1_000_000;
const toLimit = (value: string) => value === "" ? null : Math.round(Number(value) * microsPerDollar);
const fromLimit = (value: number | null) => value === null ? "" : String(value / microsPerDollar);

export function AdminAISettingsScreen({ api }: { api: ApiClient }) {
  const [settings, setSettings] = useState<AISettings | null>(null);
  const [models, setModels] = useState<AISettingsUpdate["models"]>({});
  const [daily, setDaily] = useState("");
  const [monthly, setMonthly] = useState("");
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    let active = true;
    void api.getAdminAISettings().then((next) => {
      if (!active) return;
      setSettings(next);
      setModels(next.models);
      setDaily(fromLimit(next.daily_limit_micros));
      setMonthly(fromLimit(next.monthly_limit_micros));
    }).catch((cause: unknown) => {
      if (active) setError(cause instanceof Error ? cause.message : "AI settings could not be loaded.");
    });
    return () => { active = false; };
  }, [api]);

  const save = async () => {
    setSaving(true);
    setSaved(false);
    setError("");
    try {
      const next = await api.saveAdminAISettings({
        models,
        daily_limit_micros: toLimit(daily),
        monthly_limit_micros: toLimit(monthly),
      });
      setSettings(next);
      setModels(next.models);
      setSaved(true);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "AI settings could not be saved.");
    } finally {
      setSaving(false);
    }
  };

  return (
    <section className="admin-ai-settings">
      <h1>AI settings</h1>
      {error && <p className="outreach-generation-error" role="alert">{error}</p>}
      {!settings && !error && <p role="status">Loading AI settings…</p>}
      {settings && (
        <form onChange={() => setSaved(false)} onSubmit={(event) => { event.preventDefault(); void save(); }}>
          <fieldset disabled={saving}>
            <legend>Models</legend>
            {workflows.map(({ id, label }) => {
              const rate = settings.options.find((option) => option.id === (models[id] || settings.default_model));
              return (
                <label key={id}>
                  <span>{label}</span>
                  <select value={models[id] ?? ""} onChange={(event) => setModels((previous) => ({
                    ...previous, [id]: event.target.value || null,
                  }))}>
                    <option value="">Server default{settings.default_model ? ` · ${settings.default_model}` : ""}</option>
                    {settings.options.map((option) => (
                      <option key={option.id} value={option.id} disabled={!option.available}>
                        {option.label}{option.available ? "" : " · Provider key required"}
                      </option>
                    ))}
                  </select>
                  {rate && <small>USD per 1M tokens · ${rate.input_usd_per_million} input · ${rate.output_usd_per_million} output</small>}
                </label>
              );
            })}
          </fieldset>
          <fieldset disabled={saving}>
            <legend>Spending limits (USD)</legend>
            <div className="admin-ai-budgets">
              <label>
                <span>Daily limit</span>
                <input type="number" min="0" max="100000" step="0.000001" placeholder="No limit" value={daily} onChange={(event) => setDaily(event.target.value)} />
                <small>Today · {formatAIUsd(settings.daily_used_micros)}</small>
              </label>
              <label>
                <span>Monthly limit</span>
                <input type="number" min="0" max="100000" step="0.000001" placeholder="No limit" value={monthly} onChange={(event) => setMonthly(event.target.value)} />
                <small>This month · {formatAIUsd(settings.monthly_used_micros)}</small>
              </label>
            </div>
            <small>Usage includes reserved costs. Limits reset in Toronto time. Enter 0 to pause requests.</small>
          </fieldset>
          <div className="admin-header-actions">
            <button className="admin-primary-button" type="submit" disabled={saving}>{saving ? "Saving…" : "Save settings"}</button>
            {saved && <small role="status">Saved</small>}
          </div>
        </form>
      )}
    </section>
  );
}
