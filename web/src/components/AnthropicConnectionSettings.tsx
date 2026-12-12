import { KeyRound } from "lucide-react";
import { useEffect, useState } from "react";
import type { ApiClient } from "../api/client";
import type { AnthropicConnection } from "../types/domain";

export function AnthropicConnectionSettings({ api }: { api: ApiClient }) {
  const [connection, setConnection] = useState<AnthropicConnection | null>(null);
  const [apiKey, setApiKey] = useState("");
  const [model, setModel] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    let active = true;
    void api.getAnthropicConnection()
      .then((next) => {
        if (active) {
          setConnection(next);
          setModel(next.model);
        }
      })
      .catch((cause: unknown) => {
        if (active) setError(cause instanceof Error ? cause.message : "Could not load the Anthropic connection.");
      });
    return () => { active = false; };
  }, [api]);

  const update = async (action: () => Promise<AnthropicConnection>) => {
    setBusy(true);
    setError("");
    try {
      const next = await action();
      setConnection(next);
      setModel(next.model);
      setApiKey("");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not update the Anthropic connection.");
    } finally {
      setBusy(false);
    }
  };

  const rate = connection?.models.find((option) => option.id === model);

  return (
    <section className="product-profile-section" aria-labelledby="anthropic-connection">
      <header className="product-profile-section-heading">
        <KeyRound size={14} aria-hidden="true" />
        <div>
          <h2 id="anthropic-connection">Anthropic</h2>
          <p>Generate private demo drafts using your own Anthropic API account.</p>
        </div>
      </header>
      <div className="product-profile-section-fields">
        {error ? <p className="outreach-generation-error" role="alert">{error}</p> : null}
        {!connection && !error ? <p role="status">Loading connection…</p> : null}
        {connection?.configured ? (
          <form className="workspace-ai-models-form" onSubmit={(event) => {
            event.preventDefault();
            void update(() => api.saveAnthropicConnection(model, apiKey.trim()));
          }}>
            {connection.connected ? <small role="status">Connected</small> : null}
            <label className="product-settings-field">
              <span className="product-settings-label">Anthropic API key</span>
              <input type="password" autoComplete="off" className="product-settings-input" spellCheck={false}
                placeholder={connection.connected ? "Enter a new key to replace it" : "Paste your Anthropic API key"}
                value={apiKey} maxLength={512} required={!connection.connected} disabled={busy}
                onChange={(event) => setApiKey(event.target.value)} />
            </label>
            <label className="product-settings-field">
              <span className="product-settings-label">Demo model</span>
              <select className="product-settings-input" value={model} disabled={busy} onChange={(event) => setModel(event.target.value)}>
                {connection.models.map((option) => <option key={option.id} value={option.id}>{option.label}</option>)}
              </select>
              {rate ? <small className="product-settings-copy-hint">
                ${rate.input_usd_per_million} input · ${rate.output_usd_per_million} output per 1M tokens (USD)
              </small> : null}
            </label>
            <div className="workspace-ai-models-actions">
              <button className="runbtn" type="submit"
                disabled={busy || (!apiKey.trim() && (!connection.connected || model === connection.model))}>
                {busy ? "Saving…" : connection.connected ? "Save connection" : "Connect Anthropic"}
              </button>
              {connection.connected ? <button type="button" className="secondary"
                disabled={busy} onClick={() => void update(() => api.disconnectAnthropic())}>Disconnect</button> : null}
            </div>
          </form>
        ) : connection ? <p>Secure storage for Anthropic API keys is unavailable.</p> : null}
      </div>
    </section>
  );
}
