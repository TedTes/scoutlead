import { useEffect, useState } from "react";
import type { ApiClient } from "../api/client";
import type { DiscoveryResult, LeadEvaluation, LeadWebsiteSummary, WebsiteFinding } from "../types/domain";

export function LeadWebsiteEvaluation({ api, contact, savedEvaluation }: {
  api: ApiClient;
  contact: DiscoveryResult;
  savedEvaluation?: LeadWebsiteSummary;
}) {
  const evaluationKey = contact.business_id ? `business:${contact.business_id}` : `lead:${contact.id}`;
  const [evaluation, setEvaluation] = useState<LeadEvaluation | null>();
  const [failed, setFailed] = useState(false);
  const [revision, setRevision] = useState(0);

  useEffect(() => {
    if (savedEvaluation) return;
    let canceled = false;
    let timer: number | undefined;

    const load = async () => {
      try {
        const response = await api.getLeadEvaluationStatus([evaluationKey]);
        if (canceled) return;
        const result = response[evaluationKey];
        setEvaluation(result ?? null);
        if (result?.status === "queued" || result?.status === "running") {
          timer = window.setTimeout(() => void load(), 3000);
        }
      } catch {
        if (!canceled) setFailed(true);
      }
    };

    void load();
    return () => {
      canceled = true;
      window.clearTimeout(timer);
    };
  }, [api, evaluationKey, revision, savedEvaluation]);

  if (savedEvaluation) {
    return savedEvaluation.findings.length > 0
      ? <WebsiteFindingsList findings={savedEvaluation.findings} />
      : <p>{savedEvaluation.website_detail}</p>;
  }
  if (failed) {
    return (
      <p role="alert">
        Website evaluation couldn’t be loaded.{" "}
        <button type="button" className="secondary" onClick={() => {
          setFailed(false);
          setRevision((current) => current + 1);
        }}>Retry</button>
      </p>
    );
  }
  if (evaluation === undefined) return <p role="status">Loading website evaluation…</p>;
  const inProgress = evaluation?.status === "queued" || evaluation?.status === "running";
  const review = evaluation?.review;
  const findings = review?.findings ?? [];
  if (inProgress) return <p role="status">Website evaluation in progress…</p>;
  if (findings.length > 0) return <WebsiteFindingsList findings={findings} />;
  return <p>{review?.assessment?.website_detail || "No completed website checks."}</p>;
}

export function WebsiteFindingsList({ findings }: { findings: WebsiteFinding[] }) {
  if (findings.length === 0) return null;
  return (
    <dl className="drawer-source-data drawer-business-attributes" aria-label="Website findings">
      {findings.map(({ id, label, observation }) => (
        <div key={id}>
          <dt>{label}</dt>
          <dd>{observation}</dd>
        </div>
      ))}
    </dl>
  );
}
