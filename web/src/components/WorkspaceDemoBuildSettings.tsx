import { PanelsTopLeft } from "lucide-react";
import { useEffect, useState } from "react";
import type { ApiClient } from "../api/client";
import type { WorkspaceDemoBuildSettings as DemoBuildSettings } from "../types/domain";

export function WorkspaceDemoBuildSettings({ api }: { api: ApiClient }) {
  const [settings, setSettings] = useState<DemoBuildSettings | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    let active = true;
    void api.getDemoBuildSettings()
      .then((next) => { if (active) setSettings(next); })
      .catch((cause: unknown) => {
        if (active) setError(cause instanceof Error ? cause.message : "Could not load demo settings.");
      });
    return () => { active = false; };
  }, [api]);

  const save = async (enabled: boolean) => {
    setSaving(true);
    setError("");
    try {
      setSettings(await api.saveDemoBuildSettings(enabled));
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not save demo settings.");
    } finally {
      setSaving(false);
    }
  };

  return (
    <section className="product-profile-section" aria-labelledby="workspace-demo-builds">
      <header className="product-profile-section-heading">
        <PanelsTopLeft size={14} aria-hidden="true" />
        <h2 id="workspace-demo-builds">Demo builds</h2>
      </header>
      <div className="product-profile-section-fields">
        {!settings && !error && <p role="status">Loading demo settings…</p>}
        {settings && (
          <>
            <label className="workspace-demo-build-toggle">
              <input type="checkbox" role="switch" checked={settings.enabled} disabled={saving || !settings.available} onChange={(event) => void save(event.target.checked)} />
              <span>Allow manual demo builds</span>
            </label>
            <small className="product-settings-copy-hint">
              {settings.available
                ? "Build a demo from a shortlisted lead. Turning this off cancels queued builds."
                : "Demo publishing is unavailable for this workspace."}
            </small>
            {saving && <small role="status">Saving…</small>}
          </>
        )}
        {error && <p className="outreach-generation-error" role="alert">{error}</p>}
      </div>
    </section>
  );
}
