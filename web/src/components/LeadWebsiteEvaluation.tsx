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
  const checks = (review?.scorecard?.checks ?? []).map((check) => ({
    id: check.id,
    label: check.label,
    value: check.override?.value ?? check.value,
  }));
  const weakChecks = checks.filter(({ value }) => value === "fail" || value === "partial");
  const noWebsite = !review?.scorecard && review?.evidence?.some(({ key, value }) => (
    key === "website_status" && value === "missing"
  ));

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
  if (!weakChecks.length) {
    if (evaluation?.status === "queued" || evaluation?.status === "running") {
      return <p role="status">Website evaluation in progress…</p>;
    }
    if (noWebsite) return <p>No website found.</p>;
    if (checks.some(({ value }) => value === "pass")) {
      return <p>No weak attributes found in completed checks.</p>;
    }
    return <p>No completed website checks.</p>;
  }

  return (
    <section className="lead-website-evaluation" aria-labelledby="weak-attributes-title">
      <h3 id="weak-attributes-title">Weak attributes</h3>
      <dl className="drawer-source-data drawer-business-attributes">
        {weakChecks.map(({ id, label, value }) => (
          <div key={id}>
            <dt>{label}</dt>
            <dd className={value === "fail" ? "is-failed" : "is-partial"}>
              {value === "fail" ? "Fail" : "Partial"}
            </dd>
          </div>
        ))}
      </dl>
    </section>
  );
}
