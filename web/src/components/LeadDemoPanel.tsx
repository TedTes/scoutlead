import { ExternalLink, RotateCw } from "lucide-react";
import { useEffect, useState } from "react";
import type { ApiClient } from "../api/client";
import type { DemoVisit, LeadDemo, OutreachDraftChannel, OutreachTemplate, VettingReview } from "../types/domain";
import { AICostEstimate } from "./AICostEstimate";

const channelOptions: { value: OutreachDraftChannel; label: string }[] = [
  { value: "sms", label: "Text" },
  { value: "email", label: "Email" },
  { value: "instagram", label: "Instagram" },
  { value: "call", label: "Call notes" },
];

export function LeadDemoPanel({
  api, leadId, demo, onChange, onGenerate, blocked, generating, generationError,
}: {
  api: ApiClient;
  leadId: string;
  demo: LeadDemo;
  onChange: (value: LeadDemo) => void;
  onGenerate: (channels: OutreachDraftChannel[], templateId: string | null) => Promise<void>;
  blocked: boolean;
  generating: boolean;
  generationError: string;
}) {
  const [url, setUrl] = useState("");
  const [features, setFeatures] = useState("");
  const [attaching, setAttaching] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [templates, setTemplates] = useState<OutreachTemplate[]>([]);
  const [templateId, setTemplateId] = useState("");
  const [channels, setChannels] = useState<OutreachDraftChannel[]>([]);
  const running = demo.status === "queued" || demo.status === "building";

  useEffect(() => {
    if (demo.status !== "approved") return;
    let current = true;
    void api.listOutreachTemplates()
      .then((rows) => { if (current) setTemplates(rows); })
      .catch(() => { if (current) setError("Saved templates could not be loaded."); });
    return () => { current = false; };
  }, [api, demo.status]);

  useEffect(() => {
    if (!running) return;
    let current = true;
    const timer = window.setInterval(() => {
      void api.getLeadDemo(leadId)
        .then((state) => { if (current) onChange(state); })
        .catch(() => { if (current) setError("Demo status could not be refreshed."); });
    }, 4000);
    return () => {
      current = false;
      window.clearInterval(timer);
    };
  }, [api, leadId, running, onChange]);

  const run = async (action: () => Promise<LeadDemo>) => {
    setBusy(true);
    setError("");
    try {
      onChange(await action());
      setAttaching(false);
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
          {running ? <p role="status"><RotateCw className="spin" size={14} />{demo.status === "queued" ? "Demo queued" : "Building demo…"}</p> : null}
          {demo.status === "failed" ? <p role="alert">{demo.error || "The demo build failed. Retry or attach an existing preview."}</p> : null}
          {demo.url ? (
            <>
              <a href={demo.url} target="_blank" rel="noreferrer">Open demo <ExternalLink size={14} /></a>
              {demo.features.length ? <ul>{demo.features.map((feature) => <li key={feature}>{feature}</li>)}</ul> : null}
              <p>{demo.status === "approved" ? "Approved for outreach" : "Ready for your review"}</p>
            </>
          ) : null}
          {!running && !demo.url && demo.can_build && <AICostEstimate api={api} workflow="demo" />}
          {!running ? (
            <div className="lead-demo-actions">
              {!demo.url && demo.can_build ? <button type="button" disabled={busy} onClick={() => void run(() => api.buildLeadDemo(leadId))}>{demo.status === "failed" ? "Retry build" : "Build demo"}</button> : null}
              {demo.status === "ready" ? <button type="button" disabled={busy || attaching} onClick={() => void run(() => api.approveLeadDemo(leadId))}>Approve demo</button> : null}
              <button type="button" className="secondary" disabled={busy} onClick={() => {
                setUrl(demo.url || "");
                setFeatures(demo.features.join("\n"));
                setAttaching(!attaching);
              }}>{attaching ? "Cancel" : demo.url ? "Replace demo" : "Attach existing demo"}</button>
            </div>
          ) : null}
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
        {demo.status === "approved" && !attaching ? (
          <div className="lead-demo-body lead-demo-fields">
            <label><span>Message template</span>
              <select value={templateId} onChange={(event) => setTemplateId(event.target.value)}>
                <option value="">Current message structure</option>
                {templates.map((template) => <option key={template.id} value={template.id}>{template.name}</option>)}
              </select>
            </label>
            <div className="lead-demo-actions" aria-label="Message channels">
              {channelOptions.map(({ value, label }) => (
                <label key={value} className="lead-demo-channel">
                  <input type="checkbox" checked={channels.includes(value)} disabled={generating}
                    onChange={() => setChannels((current) => current.includes(value)
                      ? current.filter((item) => item !== value)
                      : [...current, value])} />
                  {label}
                </label>
              ))}
            </div>
            <button type="button" disabled={blocked || busy || generating || !channels.length}
              onClick={() => void onGenerate(channels, templateId || null)}>
              {generating ? "Generating…" : "Generate drafts"}
            </button>
            <AICostEstimate api={api} workflow="outreach" />
            {generationError ? <p className="outreach-generation-error" role="alert">{generationError}</p> : null}
          </div>
        ) : null}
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
