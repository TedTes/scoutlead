import { useEffect, useState } from "react";
import type { ApiClient } from "../api/client";
import type { DiscoveryResult, WebsiteCheck } from "../types/domain";

const valueLabels = { pass: "Pass", partial: "Partial", fail: "Fail" };

export function LeadWebsiteAttributes({ api, contact }: {
  api: ApiClient;
  contact: DiscoveryResult;
}) {
  const evaluationKey = contact.business_id ? `business:${contact.business_id}` : `lead:${contact.id}`;
  const [checks, setChecks] = useState<WebsiteCheck[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [revision, setRevision] = useState(0);

  useEffect(() => {
    let canceled = false;
    let timer: number | undefined;

    const load = async () => {
      try {
        const response = await api.getLeadEvaluationStatus([evaluationKey]);
        if (canceled) return;
        const evaluation = response[evaluationKey];
        setChecks(evaluation?.review?.scorecard?.checks ?? []);
        if (evaluation?.status === "queued" || evaluation?.status === "running") {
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

  const attributes = (checks ?? []).flatMap((check) => {
    const value = check.override?.value ?? check.value;
    return value === "unknown" ? [] : [{ id: check.id, label: check.label, value: valueLabels[value] }];
  });

  return (
    <>
      {failed ? (
        <p role="alert">
          Website attributes couldn’t be loaded.{" "}
          <button type="button" className="secondary" onClick={() => {
            setFailed(false);
            setRevision((current) => current + 1);
          }}>Retry</button>
        </p>
      ) : checks === null ? <p role="status">Loading website attributes…</p> : null}
      {attributes.length ? (
        <section className="lead-website-attributes" aria-label="Website attributes">
          <h3>Website attributes</h3>
          <dl className="drawer-source-data drawer-business-attributes">
            {attributes.map(({ id, label, value }) => (
              <div key={id}>
                <dt>{label}</dt>
                <dd>{value}</dd>
              </div>
            ))}
          </dl>
        </section>
      ) : null}
    </>
  );
}
