import { useEffect, useState } from "react";
import type { ApiClient } from "../api/client";
import type { AIWorkflow, WorkspaceAIModels } from "../types/domain";

const workflows: { id: AIWorkflow; label: string }[] = [
  { id: "vetting", label: "Lead vetting" },
  { id: "outreach", label: "Outreach drafts" },
];

export function WorkspaceAIModelSettings({ api }: { api: ApiClient }) {
  const [settings, setSettings] = useState<WorkspaceAIModels | null>(null);
  const [models, setModels] = useState<WorkspaceAIModels["models"]>({});
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    let current = true;
    void api.getWorkspaceAIModels().then((next) => {
      if (!current) return;
      setSettings(next);
      setModels(next.models);
    }).catch((cause: unknown) => {
      if (current) setError(cause instanceof Error ? cause.message : "Could not load AI models.");
    });
    return () => { current = false; };
  }, [api]);

  const changed = workflows.some(({ id }) => (models[id] || "") !== (settings?.models[id] || ""));

  const save = async () => {
    setSaving(true);
    setSaved(false);
    setError("");
    try {
      const next = await api.saveWorkspaceAIModels(models);
      setSettings(next);
      setModels(next.models);
      setSaved(true);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not save AI models.");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="account-model-settings">
      {error && <p className="outreach-generation-error" role="alert">{error}</p>}
      {!settings && !error && <p role="status">Loading models…</p>}
      {settings && (
        <form className="workspace-ai-models-form" onSubmit={(event) => { event.preventDefault(); void save(); }}>
          <div className="account-model-fields">
            {workflows.map(({ id, label }) => {
              const defaultModel = settings.default_models[id];
              const defaultLabel = settings.options.find((option) => option.id === defaultModel)?.label || defaultModel;
              const rate = settings.options.find((option) => option.id === (models[id] || defaultModel));
              return (
                <label className="product-settings-field" key={id}>
                  <span className="product-settings-label">{label}</span>
                  <select className="product-settings-input" value={models[id] ?? ""} disabled={saving} onChange={(event) => {
                    setModels((previous) => ({ ...previous, [id]: event.target.value || null }));
                    setSaved(false);
                  }}>
                    <option value="">Default{defaultLabel ? ` · ${defaultLabel}` : ""}</option>
                    {settings.options.map((option) => (
                      <option key={option.id} value={option.id} disabled={!option.available}>
                        {option.label}{option.available ? "" : " · Unavailable"}
                      </option>
                    ))}
                  </select>
                  {rate && <small className="product-settings-copy-hint">
                    ${rate.input_usd_per_million} input · ${rate.output_usd_per_million} output per 1M tokens (USD)
                  </small>}
                </label>
              );
            })}
          </div>
          <div className="workspace-ai-models-actions">
            <button className="runbtn" type="submit" disabled={!changed || saving}>{saving ? "Saving…" : "Save models"}</button>
            {saved && <small role="status">Saved</small>}
          </div>
        </form>
      )}
    </div>
  );
}
