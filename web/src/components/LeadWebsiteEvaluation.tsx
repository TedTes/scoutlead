import { useEffect, useState } from "react";
import type { ApiClient } from "../api/client";
import type { DiscoveryResult, LeadEvaluation } from "../types/domain";

export function LeadWebsiteEvaluation({ api, contact }: {
  api: ApiClient;
  contact: DiscoveryResult;
}) {
  const evaluationKey = contact.business_id ? `business:${contact.business_id}` : `lead:${contact.id}`;
  const [evaluation, setEvaluation] = useState<LeadEvaluation | null>();
  const [failed, setFailed] = useState(false);
  const [revision, setRevision] = useState(0);

  useEffect(() => {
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
  }, [api, evaluationKey, revision]);

  const review = evaluation?.review;
  const checks = review?.scorecard?.checks ?? [];
  const issues = checks.filter((check) => {
    const value = check.override?.value ?? check.value;
    return value === "fail" || value === "partial";
  });
  const findings = issues.flatMap((check) => {
    const observation = (check.override ? check.override.evidence : check.observation || check.evidence)?.trim();
    return observation ? [{ id: check.id, label: check.label, observation }] : [];
  });
  const noWebsite = !review?.scorecard && review?.evidence?.some(({ key, value }) => (
    key === "website_status" && value === "missing"
  ));
  if (review?.assessment) {
    const count = review.assessment.review_count;
    findings.unshift({
      id: "google-review-count",
      label: "Google review count",
      observation: count == null ? "Missing" : count.toLocaleString(),
    });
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
  const checksCompleted = checks.some((check) => (check.override?.value ?? check.value) !== "unknown");

  return (
    <>
      {inProgress && <p role="status">Website evaluation in progress…</p>}
      {!inProgress && noWebsite && <p>No website found.</p>}
      {!inProgress && !noWebsite && !checksCompleted && <p>No completed website checks.</p>}
      {findings.length > 0 && (
        <section className="lead-website-evaluation" aria-labelledby="website-findings-title">
          <h3 id="website-findings-title">Findings</h3>
          <dl className="drawer-source-data drawer-business-attributes">
            {findings.map(({ id, label, observation }) => (
              <div key={id}>
                <dt>{label}</dt>
                <dd>{observation}</dd>
              </div>
            ))}
          </dl>
        </section>
      )}
      {!inProgress && checksCompleted && !issues.length && <p>Completed website checks found no issues.</p>}
    </>
  );
}
