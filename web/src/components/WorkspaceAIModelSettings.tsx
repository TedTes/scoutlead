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
  const [loadError, setLoadError] = useState("");
  const [saveError, setSaveError] = useState("");

  useEffect(() => {
    let current = true;
    void api.getWorkspaceAIModels().then((next) => {
      if (!current) return;
      setSettings(next);
      setModels(next.models);
    }).catch((cause: unknown) => {
      if (current) setLoadError(cause instanceof Error ? cause.message : "Could not load AI models.");
    });
    return () => { current = false; };
  }, [api]);

  const changed = settings && workflows.some(({ id }) => (models[id] || "") !== (settings.models[id] || ""));

  const save = async () => {
    if (saving || !changed) return;
    setSaving(true);
    setSaved(false);
    setSaveError("");
    try {
      const next = await api.saveWorkspaceAIModels(models);
      setSettings(next);
      setModels(next.models);
      setSaved(true);
    } catch (cause) {
      setSaveError(cause instanceof Error ? cause.message : "Could not save AI models.");
    } finally {
      setSaving(false);
    }
  };

  return (
    <form className="account-model-settings" onSubmit={(event) => { event.preventDefault(); void save(); }}>
      {loadError ? <p className="outreach-generation-error" role="alert">{loadError}</p> : null}
      {!settings && !loadError ? <p role="status">Loading models…</p> : null}
      <div className="account-model-fields">
        {settings && workflows.map(({ id, label }) => {
          const defaultModel = settings.default_models[id];
          const defaultLabel = settings.options.find((option) => option.id === defaultModel)?.label || defaultModel;
          const rate = settings.options.find((option) => option.id === (models[id] || defaultModel));
          const controlId = `workspace-ai-model-${id}`;
          return (
            <div className="account-model-field" key={id}>
              <label className="account-model-label" htmlFor={controlId}>{label}</label>
              <div className="account-model-control">
                <select id={controlId} className="product-settings-input" value={models[id] ?? ""} disabled={saving} onChange={(event) => {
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
                {rate ? <small className="product-settings-copy-hint">
                  ${rate.input_usd_per_million} input · ${rate.output_usd_per_million} output per 1M tokens (USD)
                </small> : null}
              </div>
            </div>
          );
        })}
      </div>
      {saveError ? <p className="outreach-generation-error" role="alert">{saveError}</p> : null}
      <div className="settings-form-actions">
        {saved ? <small role="status">Saved</small> : null}
        <button className="runbtn" type="submit" disabled={!changed || saving}>
          {saving ? "Saving…" : "Save models"}
        </button>
      </div>
    </form>
  );
}
