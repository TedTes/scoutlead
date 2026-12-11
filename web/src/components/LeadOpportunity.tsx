import type { LeadWebsiteSummary, WebsiteFinding } from "../types/domain";

// Best-opportunity order for the Leads inbox. Earlier groups rank higher; keep this
// in step with OPPORTUNITY_FINDING_ORDER in agent/leads/opportunity.py, which sorts
// the list. Checks not listed here stay visible in Evaluation but never set a rank.
const PRIORITY_GROUPS: { ids: string[]; short: Record<string, string> }[] = [
  { ids: ["C2"], short: { C2: "No quote form" } },
  { ids: ["C1"], short: { C1: "Phone not tappable" } },
  { ids: ["C3"], short: { C3: "No clear call to action" } },
  {
    ids: ["M1", "M2", "M4", "M5"],
    short: { M1: "Scrolls sideways on mobile", M2: "Mobile header overlaps", M4: "Small text on mobile", M5: "Small tap targets" },
  },
  { ids: ["S1"], short: { S1: "No HTTPS" } },
  { ids: ["S2"], short: { S2: "Phone differs from Google" } },
  { ids: ["K3", "K4"], short: { K3: "Services unclear", K4: "Service areas missing" } },
  { ids: ["T1", "T2"], short: { T1: "Google rating not shown", T2: "Review count out of date" } },
  { ids: ["T8", "T4"], short: { T8: "No real job photos", T4: "No named testimonials" } },
];

const NO_WEBSITE_ID = "website-status";

const RANK_BY_ID = new Map<string, number>(
  PRIORITY_GROUPS.flatMap((group, index) => group.ids.map((id) => [id, index] as const)),
);
const SHORT_LABEL_BY_ID = new Map<string, string>(
  PRIORITY_GROUPS.flatMap((group) => Object.entries(group.short)),
);

export type OpportunityStrength = "no_website" | "strong" | "good" | "fair";

export type LeadOpportunitySummary = {
  strength: OpportunityStrength;
  /** Ranked findings that move the lead up, highest priority first. */
  ranked: WebsiteFinding[];
  /** Findings outside the ranking order (still shown in Evaluation). */
  otherCount: number;
};

export function summarizeOpportunity(summary: LeadWebsiteSummary | undefined): LeadOpportunitySummary | null {
  const findings = summary?.findings ?? [];
  if (!findings.length) return null;
  if (findings.some((finding) => finding.id === NO_WEBSITE_ID)) {
    return { strength: "no_website", ranked: [], otherCount: 0 };
  }
  const ranked = findings
    .filter((finding) => RANK_BY_ID.has(finding.id))
    .sort((a, b) => RANK_BY_ID.get(a.id)! - RANK_BY_ID.get(b.id)!);
  const otherCount = findings.length - ranked.length;
  const top = ranked.length ? RANK_BY_ID.get(ranked[0].id)! : PRIORITY_GROUPS.length;
  const strength: OpportunityStrength = top <= 2 ? "strong" : top <= 5 ? "good" : "fair";
  return { strength, ranked, otherCount };
}

export function findingShortLabel(finding: WebsiteFinding) {
  // A partial S1 means HTTPS works but http doesn't redirect to it.
  if (finding.id === "S1" && /redirect/i.test(finding.observation)) return "No HTTPS redirect";
  return SHORT_LABEL_BY_ID.get(finding.id) || finding.label;
}

const STRENGTH_LABEL: Record<OpportunityStrength, string> = {
  no_website: "No website",
  strong: "Strong",
  good: "Good",
  fair: "Fair",
};

const STRENGTH_BARS: Record<Exclude<OpportunityStrength, "no_website">, number> = {
  strong: 3,
  good: 2,
  fair: 1,
};

export function OpportunityMeter({ opportunity }: { opportunity: LeadOpportunitySummary }) {
  const { strength } = opportunity;
  if (strength === "no_website") {
    return <span className="lead-opportunity-meter is-no-website">No website</span>;
  }
  const bars = STRENGTH_BARS[strength];
  const label = `${STRENGTH_LABEL[strength]} opportunity`;
  return (
    <span className={`lead-opportunity-meter is-${strength}`} title={label} aria-label={label}>
      <span className="lead-opportunity-bars" aria-hidden="true">
        {[1, 2, 3].map((bar) => <i key={bar} className={bar <= bars ? "is-on" : ""} />)}
      </span>
      {STRENGTH_LABEL[strength]}
    </span>
  );
}

export function OpportunityPitch({ opportunity, max = 2 }: { opportunity: LeadOpportunitySummary; max?: number }) {
  if (opportunity.strength === "no_website") {
    return <span className="lead-opportunity-pitch">No website found — build a new site</span>;
  }
  const shown = opportunity.ranked.slice(0, max);
  const remaining = opportunity.ranked.length - shown.length + opportunity.otherCount;
  if (!shown.length) {
    return remaining
      ? <span className="lead-opportunity-pitch is-minor">{remaining} minor website {remaining === 1 ? "issue" : "issues"}</span>
      : null;
  }
  return (
    <span className="lead-opportunity-pitch" title={opportunity.ranked.map((finding) => finding.label).join(" · ")}>
      {shown.map(findingShortLabel).join(" · ")}
      {remaining ? <span className="lead-opportunity-more"> +{remaining}</span> : null}
    </span>
  );
}

/** "350 21 Ave SW, Calgary, AB T2S 0G8, Canada" -> "Calgary, AB". */
export function shortLocation(address: string) {
  const parts = address
    .split(",")
    .map((part) => part.trim())
    .filter((part) => part && !/^(canada|usa|united states)$/i.test(part));
  if (!parts.length) return "";
  const regionIndex = parts.findIndex((part) => /^[A-Z]{2}(\s+[A-Z0-9]{3}\s?[A-Z0-9]{3}|\s+\d{5}(-\d{4})?)?$/.test(part));
  if (regionIndex > 0) {
    return `${parts[regionIndex - 1]}, ${parts[regionIndex].slice(0, 2)}`;
  }
  const named = parts.filter((part) => !/\d/.test(part));
  return named.slice(-2).join(", ");
}
