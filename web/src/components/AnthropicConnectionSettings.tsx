import { useEffect, useState } from "react";
import type { ApiClient } from "../api/client";
import type { AnthropicConnection } from "../types/domain";
import { IntegrationRow } from "./IntegrationRow";

export function AnthropicConnectionSettings({ api }: { api: ApiClient }) {
  const [connection, setConnection] = useState<AnthropicConnection | null>(null);
  const [apiKey, setApiKey] = useState("");
  const [expanded, setExpanded] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    let active = true;
    void api.getAnthropicConnection().then((next) => {
      if (active) setConnection(next);
    }).catch((cause: unknown) => {
      if (active) setError(cause instanceof Error ? cause.message : "Could not load the Anthropic connection.");
    });
    return () => { active = false; };
  }, [api]);

  const update = async (action: () => Promise<AnthropicConnection>) => {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      setConnection(await action());
      setApiKey("");
      setExpanded(false);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not update the Anthropic connection.");
    } finally {
      setBusy(false);
    }
  };

  const connected = Boolean(connection?.configured && connection.connected);

  return (
    <IntegrationRow title="Anthropic" logo="A" logoTone="anthropic"
      status={error ? "Needs attention" : !connection ? "Loading" : !connection.configured ? "Unavailable" : connected ? "Connected" : "Off"}
      statusTone={error ? "warning" : connected ? "on" : "off"}
      description={connection && !connection.configured ? "Secure API key storage is unavailable." : "Use your Anthropic account for website demos."}
      expanded={expanded}
      disabled={busy}
      onToggle={connection?.configured || error ? () => {
        if (expanded) setApiKey("");
        setExpanded((open) => !open);
      } : undefined}
      details={connection?.configured ? (
        <form onSubmit={(event) => {
          event.preventDefault();
          if (apiKey.trim()) void update(() => api.saveAnthropicConnection(connection.model, apiKey.trim()));
        }}>
          <label className="field">
            <span>Anthropic API key</span>
            <input type="password" autoComplete="off" spellCheck={false}
              placeholder={connected ? "Enter a new key to replace it" : "Paste your Anthropic API key"}
              value={apiKey} maxLength={512} required disabled={busy}
              onChange={(event) => setApiKey(event.target.value)} />
          </label>
          {error ? <p role="alert">{error}</p> : null}
          <div className="settings-form-actions">
            {connected ? <button type="button" className="secondary"
              disabled={busy} onClick={() => void update(() => api.disconnectAnthropic())}>Disconnect</button> : null}
            <button className="runbtn" type="submit" disabled={busy || !apiKey.trim()}>
              {busy ? "Saving…" : connected ? "Replace key" : "Connect"}
            </button>
          </div>
        </form>
      ) : error ? <p role="alert">{error}</p> : null} />
  );
}
