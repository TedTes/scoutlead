import { useEffect, useState } from "react";
import type { ApiClient } from "../api/client";
import type { AIEstimate } from "../types/domain";

type ManualWorkflow = "demo" | "outreach";

export function formatAIUsd(micros: number) {
  return new Intl.NumberFormat("en-US", {
    style: "currency",
    currency: "USD",
    maximumFractionDigits: 6,
  }).format(micros / 1_000_000);
}

export function AICostEstimate({ api, workflow, count = 1 }: {
  api: ApiClient;
  workflow: ManualWorkflow;
  count?: number;
}) {
  const [estimates, setEstimates] = useState<Record<ManualWorkflow, AIEstimate> | null>(null);

  useEffect(() => {
    let active = true;
    void api.getAIEstimates()
      .then((next) => { if (active) setEstimates(next); })
      .catch(() => { if (active) setEstimates(null); });
    return () => { active = false; };
  }, [api]);

  const estimate = estimates?.[workflow];
  if (!count || !estimate?.label) return null;
  const cost = estimate.estimated_micros;
  return <small className="ai-action-estimate">
    {estimate.label} · {cost === null ? "Estimate unavailable" : `Est. ${formatAIUsd(cost * count)} USD before retries`}
  </small>;
}
