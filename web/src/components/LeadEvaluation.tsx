import { useEffect, useState } from "react";
import type { ApiClient } from "../api/client";
import { Modal } from "../shared-ui";
import type { DiscoveryResult, LeadEvaluation, LeadEvaluationEstimate, LeadEvaluationScope } from "../types/domain";
import { formatAIUsd } from "./AICostEstimate";

const labels = {
  qualified: "Qualified",
  medium_fit: "Medium fit",
  not_qualified: "Not qualified",
  insufficient_evidence: "Insufficient evidence",
};

export function evaluationKey(lead: DiscoveryResult) {
  return lead.business_id ? `business:${lead.business_id}` : `lead:${lead.id}`;
}

export function useLeadEvaluations(api: ApiClient, keys: string[], revision: number) {
  const signature = JSON.stringify([...new Set(keys)].sort());
  const [evaluations, setEvaluations] = useState<Record<string, LeadEvaluation>>({});

  useEffect(() => {
    const requested: string[] = JSON.parse(signature);
    if (!requested.length) return;
    let cancelled = false;
    let timer: number | undefined;
    let active = false;
    const load = async () => {
      try {
        const next = await api.getLeadEvaluationStatus(requested);
        if (cancelled) return;
        setEvaluations(next);
        active = Object.values(next).some(({ status }) => status === "queued" || status === "running");
      } catch {
        // Keep the previous verdicts available through a transient status error.
      }
      if (!cancelled && active) timer = window.setTimeout(() => void load(), 3000);
    };
    void load();
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [api, signature, revision]);

  return evaluations;
}

export function LeadEvaluationBadge({ evaluation }: { evaluation: LeadEvaluation }) {
  const { review, status } = evaluation;
  const label = review ? labels[review.verdict]
    : status === "queued" ? "Evaluation queued"
    : status === "running" ? "Evaluating…"
    : "Evaluation failed";
  return <span className={`lead-evaluation-badge is-${review?.verdict || status}`}>{label}</span>;
}

export function LeadEvaluationDetail({ evaluation }: { evaluation?: LeadEvaluation }) {
  if (!evaluation) {
    return <p className="lead-evaluation-empty">Use Evaluate in the Leads toolbar to assess this business.</p>;
  }
  const { review, status, error } = evaluation;
  return (
    <section className="lead-evaluation-detail" aria-label="Lead evaluation">
      <LeadEvaluationBadge evaluation={evaluation} />
      {review ? (
        <>
          {review.model ? (
            <small className="lead-evaluation-model">{review.model} · {new Date(review.checked_at).toLocaleDateString()}</small>
          ) : (
            <small className="lead-evaluation-model">Earlier evaluation. Use Evaluate again to run the AI assessment.</small>
          )}
          <p>{review.reason}</p>
          {review.evidence.length ? (
            <ul>
              {review.evidence.map((item) => (
                <li key={item.key}>
                  <strong>{item.key.replace(/_/g, " ")}</strong> · {String(item.value)}
                  <small>
                    {item.source_url ? (
                      <a href={item.source_url} target="_blank" rel="noreferrer">{item.provider.replace(/_/g, " ")}</a>
                    ) : item.provider.replace(/_/g, " ")}
                    {" · "}{new Date(item.observed_at).toLocaleDateString()}
                  </small>
                </li>
              ))}
            </ul>
          ) : null}
        </>
      ) : status === "queued" || status === "running" ? null : (
        <p>{error || "The evaluation could not finish. Select this lead and use Evaluate to retry."}</p>
      )}
    </section>
  );
}

export function LeadEvaluationDialog({ api, selected, loadScope, onClose, onQueued }: {
  api: ApiClient;
  selected: boolean;
  loadScope: () => Promise<LeadEvaluationScope>;
  onClose: () => void;
  onQueued: (count: number) => void;
}) {
  const [proposal, setProposal] = useState<{ scope: LeadEvaluationScope; estimate: LeadEvaluationEstimate } | null>(null);
  const [error, setError] = useState("");
  const [starting, setStarting] = useState(false);
  const [revision, setRevision] = useState(0);

  useEffect(() => {
    let cancelled = false;
    const prepare = async () => {
      try {
        const scope = await loadScope();
        if (cancelled) return;
        const estimate = await api.estimateLeadEvaluation(scope);
        if (!cancelled) setProposal({ scope, estimate });
      } catch (cause) {
        if (!cancelled) setError(cause instanceof Error ? cause.message : "Could not estimate this evaluation.");
      }
    };
    void prepare();
    return () => { cancelled = true; };
  }, [api, loadScope, revision]);

  const start = async () => {
    if (!proposal || starting) return;
    setStarting(true);
    setError("");
    try {
      const { queued } = await api.startLeadEvaluation(proposal.scope, proposal.estimate.confirmation);
      onQueued(queued);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not queue the evaluation.");
      setProposal(null);
      setStarting(false);
    }
  };

  const estimate = proposal?.estimate;
  return (
    <Modal title="Evaluate leads" className="bulk-review-modal" onClose={() => { if (!starting) onClose(); }}>
      {error ? <p role="alert">{error}</p> : null}
      {!estimate && !error ? (
        <div className="loading-indicator" role="status"><span className="sl-spin" aria-hidden="true" /> Checking scope and cost…</div>
      ) : null}
      {estimate ? (
        <>
          <p>
            <strong>{estimate.total.toLocaleString()}</strong>
            {" "}{selected ? "selected" : "matching"} {estimate.total === 1 ? "lead" : "leads"}
            {selected ? "" : " across all pages"}
          </p>
          {estimate.pending ? (
            <>
              <p>{estimate.pending.toLocaleString()} to evaluate · {estimate.label} · estimated {formatAIUsd(estimate.estimated_micros)} USD</p>
              <p>The model reviews business evidence and website screenshots when available. You decide which businesses to shortlist.</p>
            </>
          ) : <p>{estimate.total ? "These leads are already evaluated or queued." : "There are no eligible leads in this selection."}</p>}
        </>
      ) : null}
      <div className="dialog-actions">
        <button className="secondary" type="button" onClick={onClose} disabled={starting}>Close</button>
        {error ? (
          <button className="secondary" type="button" onClick={() => { setError(""); setRevision((value) => value + 1); }}>Check again</button>
        ) : null}
        {estimate?.pending ? (
          <button className="runbtn" type="button" onClick={() => void start()} disabled={starting}>
            {starting ? "Queuing…" : `Evaluate ${estimate.pending.toLocaleString()}`}
          </button>
        ) : null}
      </div>
    </Modal>
  );
}
