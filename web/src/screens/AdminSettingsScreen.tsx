import { useEffect, useState } from "react";
import type { ApiClient } from "../api/client";
import "./AdminHealth.css";

/** Workspace-wide switches that need to be easy to find in an emergency. */
export function AdminSettingsScreen({ api }: { api: ApiClient }) {
  const [paused, setPaused] = useState<boolean>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    let active = true;
    void api.getAdminSmsSettings().then((result) => {
      if (active) setPaused(result.sending_paused);
    }).catch((cause: unknown) => {
      if (active) setError(cause instanceof Error ? cause.message : "Could not load SMS settings.");
    });
    return () => { active = false; };
  }, [api]);

  const toggle = async () => {
    setBusy(true);
    setError("");
    try {
      const result = await api.setAdminSmsPaused(!paused);
      setPaused(result.sending_paused);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not update SMS settings.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="admin-health">
      <header className="admin-health-header">
        <div>
          <h1>Settings</h1>
          <p>Switches that apply to every workspace.</p>
        </div>
      </header>
      {error ? <div className="admin-error" role="alert">{error}</div> : null}
      <article className="admin-setting-row">
        <div>
          <strong>Outbound SMS</strong>
          <span role="status">
            {paused === undefined ? "Loading…" : paused ? "Paused: no workspace can send text messages." : "Allowed for workspaces that connected SMS."}
          </span>
        </div>
        <button
          className={paused ? "admin-primary-button" : "admin-danger-button"}
          disabled={paused === undefined || busy}
          type="button"
          onClick={() => void toggle()}
        >
          {paused ? "Resume sending" : "Pause sending"}
        </button>
      </article>
    </section>
  );
}
