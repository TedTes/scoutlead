import { ExternalLink, RotateCw } from "lucide-react";
import { useEffect, useId, useState } from "react";
import type { ApiClient } from "../api/client";
import type { AnthropicConnection, DemoVisit, LeadDemo, VettingReview } from "../types/domain";

export function LeadDemoPanel({
  api, leadId, demo, onChange, generationAllowed = true,
}: {
  api: ApiClient;
  leadId: string;
  demo: LeadDemo;
  onChange: (value: LeadDemo) => void;
  generationAllowed?: boolean;
}) {
  const [url, setUrl] = useState("");
  const [features, setFeatures] = useState("");
  const [attaching, setAttaching] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [emailLink, setEmailLink] = useState("");
  const [copiedLink, setCopiedLink] = useState(false);
  const [connection, setConnection] = useState<AnthropicConnection | null>(null);
  const [demoModel, setDemoModel] = useState("");
  const [savingModel, setSavingModel] = useState(false);
  const [previewWidth, setPreviewWidth] = useState<"desktop" | "mobile">("desktop");
  const demoModelId = useId();
  const running = demo.generation_status === "queued" || demo.generation_status === "generating";
  const selectedModel = connection?.models.find((option) => option.id === demoModel);
  const modelChanged = demoModel !== connection?.model;

  useEffect(() => {
    if (!generationAllowed) return;
    let current = true;
    void api.getAnthropicConnection()
      .then((next) => {
        if (!current) return;
        setConnection(next);
        setDemoModel(next.model);
      })
      .catch(() => { if (current) setError("Could not check your Anthropic connection."); });
    return () => { current = false; };
  }, [api, generationAllowed]);

  useEffect(() => {
    if (!running) return;
    let current = true;
    const timer = window.setInterval(() => {
      void api.getLeadDemo(leadId)
        .then((state) => {
          if (current) {
            setError("");
            onChange(state);
          }
        })
        .catch(() => { if (current) setError("Demo status could not be refreshed."); });
    }, 4000);
    return () => {
      current = false;
      window.clearInterval(timer);
    };
  }, [api, leadId, running, onChange]);

  const saveModel = async () => {
    if (savingModel || !modelChanged || !selectedModel) return;
    setSavingModel(true);
    setError("");
    try {
      const next = await api.saveAnthropicConnection(selectedModel.id);
      setConnection(next);
      setDemoModel(next.model);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Could not save the website demo model.");
    } finally {
      setSavingModel(false);
    }
  };

  const run = async (action: () => Promise<LeadDemo>) => {
    setBusy(true);
    setError("");
    try {
      onChange(await action());
      setAttaching(false);
      setEmailLink("");
      setCopiedLink(false);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : String(failure));
    } finally {
      setBusy(false);
    }
  };

  const copyEmailLink = async () => {
    setBusy(true);
    setError("");
    try {
      const url = emailLink || (await api.createDemoTrackingLink(leadId, "email")).url;
      setEmailLink(url);
      await navigator.clipboard.writeText(url);
      setCopiedLink(true);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : String(failure));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="outreach-input-canvas">
      <section className="outreach-input-form lead-demo">
        <div className="lead-demo-body">
          {generationAllowed && connection?.configured && connection.connected && connection.models.length ? (
            <form className="lead-demo-fields" onSubmit={(event) => {
              event.preventDefault();
              void saveModel();
            }}>
              <div className="field">
                <label htmlFor={demoModelId}>Default website demo model</label>
                <select id={demoModelId} className="product-settings-input" value={demoModel} disabled={busy || running || savingModel}
                  onChange={(event) => setDemoModel(event.target.value)}>
                  {connection.models.map(({ id, label }) => <option key={id} value={id}>{label}</option>)}
                </select>
              </div>
              {selectedModel ? <small className="product-settings-copy-hint">
                ${selectedModel.input_usd_per_million} input · ${selectedModel.output_usd_per_million} output per 1M tokens (USD)
              </small> : null}
              {modelChanged ? <button className="secondary" type="submit" disabled={busy || running || savingModel}>
                {savingModel ? "Saving…" : "Save model"}
              </button> : null}
            </form>
          ) : null}
          <div className="lead-demo-actions">
            {generationAllowed && connection?.configured && connection.connected ? (
              <>
                <button type="button" disabled={busy || running || savingModel || modelChanged}
                  onClick={() => void run(() => api.requestDemoDraft(leadId))}>
                  {demo.draft ? "Generate another draft" : "Generate demo draft"}
                </button>
                <small>Billed to your Anthropic account</small>
              </>
            ) : null}
            {connection?.configured && !connection.connected ? <p>Connect your Anthropic API key under Tools in Settings to generate a demo draft.</p> : null}
            {connection && !connection.configured ? <p>The Anthropic connection is unavailable.</p> : null}
            {!generationAllowed ? <p>Anthropic demo drafts are turned off for this product.</p> : null}
          </div>
          {running ? <p role="status"><RotateCw className="spin" size={14} />{demo.generation_status === "queued" ? "Demo draft queued" : "Generating demo draft…"}</p> : null}
          {demo.generation_status === "failed" ? <p role="alert">{demo.error || "The demo draft could not be generated. Try again."}</p> : null}
          {demo.draft ? (
            <>
              <header className="lead-demo-actions">
                <strong>Private preview</strong>
                <div className="lead-demo-preview-controls" aria-label="Preview width" role="group">
                  <button className="secondary" type="button" aria-pressed={previewWidth === "desktop"}
                    onClick={() => setPreviewWidth("desktop")}>Desktop</button>
                  <button className="secondary" type="button" aria-pressed={previewWidth === "mobile"}
                    onClick={() => setPreviewWidth("mobile")}>Mobile</button>
                </div>
              </header>
              <div className={`lead-demo-preview is-${previewWidth}`}>
                <iframe title="Private demo draft" srcDoc={demo.draft.html} sandbox="" referrerPolicy="no-referrer" />
              </div>
              <strong>Proposed improvements</strong>
              <ul>{demo.draft.improvements.map((improvement, index) => <li key={index}>{improvement}</li>)}</ul>
            </>
          ) : null}
          {demo.url ? (
            <>
              <a href={demo.url} target="_blank" rel="noreferrer">Open demo <ExternalLink size={14} /></a>
              {demo.features.length ? <ul>{demo.features.map((feature) => <li key={feature}>{feature}</li>)}</ul> : null}
              <p>{demo.status === "approved" ? "Approved for outreach" : "Ready for your review"}</p>
            </>
          ) : null}
          <div className="lead-demo-actions">
            {demo.status === "ready" ? <button type="button" disabled={busy || attaching}
              onClick={() => void run(() => api.approveLeadDemo(leadId))}>Approve for outreach</button> : null}
            <button type="button" className="secondary" disabled={busy} onClick={() => {
              setUrl(demo.url || "");
              setFeatures(demo.features.join("\n"));
              setAttaching(!attaching);
            }}>{attaching ? "Cancel" : demo.url ? "Replace hosted link" : "Attach existing demo"}</button>
          </div>
          {attaching ? (
            <form className="lead-demo-fields" onSubmit={(event) => {
              event.preventDefault();
              void run(() => api.attachLeadDemo(leadId, url, features.split("\n").map((line) => line.trim()).filter(Boolean)));
            }}>
              <label><span>Demo URL</span><input type="url" value={url} onChange={(event) => setUrl(event.target.value)} required /></label>
              <label><span>Features shown in the demo · one per line</span><textarea rows={3} value={features} onChange={(event) => setFeatures(event.target.value)} /></label>
              <button type="submit" disabled={busy || !url.trim()}>Attach</button>
            </form>
          ) : null}
          {error ? <p className="outreach-generation-error" role="alert">{error}</p> : null}
        </div>
        {demo.status === "approved" && !attaching && demo.tracking_available ? (
          <div className="lead-demo-body lead-demo-fields">
            {emailLink ? <label><span>Tracked email link</span><input readOnly value={emailLink} /></label> : null}
            <button type="button" disabled={busy} onClick={() => void copyEmailLink()}>
              {copiedLink ? "Copied" : "Copy tracked email link"}
            </button>
          </div>
        ) : null}
        {demo.status === "approved" && !attaching && !demo.tracking_available
          ? <div className="lead-demo-body"><p>Visit tracking is unavailable for this demo.</p></div> : null}
      </section>
    </div>
  );
}

const visitLabels: Record<string, string> = {
  email: "Demo visited via email",
  text: "Demo visited via text",
  instagram: "Demo visited from Instagram",
  whatsapp: "Demo visited from WhatsApp",
  facebook: "Demo visited from Facebook",
};

export function DemoVisitActivity({ api, leadId }: { api: ApiClient; leadId: string }) {
  const [visits, setVisits] = useState<DemoVisit[] | null>(null);
  const [error, setError] = useState("");
  const [refresh, setRefresh] = useState(0);

  useEffect(() => {
    let current = true;
    setError("");
    void api.listDemoVisits(leadId)
      .then((items) => { if (current) setVisits(items); })
      .catch((failure) => { if (current) setError(failure instanceof Error ? failure.message : String(failure)); });
    return () => { current = false; };
  }, [api, leadId, refresh]);

  return (
    <section className="outreach-input-form lead-demo-body">
      <header className="lead-demo-actions">
        <strong>Demo visits</strong>
        <button className="secondary" type="button" onClick={() => setRefresh((count) => count + 1)}>Refresh</button>
      </header>
      {error ? <p role="alert">{error}</p> : visits === null ? <p role="status">Loading visits…</p> : !visits.length ? <p>No visits recorded yet.</p> : (
        <ol className="outreach-contact-timeline">
          {visits.map((visit) => (
            <li key={visit.id}><span className="outreach-contact-dot" />
              <div>
                <strong>{visitLabels[visit.channel || ""] || "Demo visited · unknown channel"}</strong>
                <span>{new Date(visit.visited_at).toLocaleString()}{visit.seconds > 0 ? ` · ${visit.seconds}s on page` : ""}</span>
              </div>
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}

const recommendationLabels = {
  high_potential: "High potential",
  pass: "Low potential",
  insufficient_evidence: "Insufficient evidence",
};

export function LeadVettingReview({ api, audienceId }: { api: ApiClient; audienceId: string }) {
  const [reviews, setReviews] = useState<VettingReview[]>([]);
  useEffect(() => {
    let current = true;
    void api.listLeadVetting(audienceId).then((items) => {
      if (current) setReviews(items);
    }).catch(() => undefined);
    return () => { current = false; };
  }, [api, audienceId]);
  if (!reviews.length) return null;
  const recommended = reviews.filter((review) => review.recommendation === "high_potential").length;
  return (
    <details className="lead-vetting">
      <summary>Vetting pilot · {recommended} of {reviews.length} recommended</summary>
      <ul>
        {reviews.map((review) => (
          <li key={review.business_id}>
            <strong>{review.business_name}</strong>
            <span>{recommendationLabels[review.recommendation]} · {new Date(review.checked_at).toLocaleDateString()}</span>
            <p>{review.reason}</p>
          </li>
        ))}
      </ul>
    </details>
  );
}
