import { useEffect, useState } from "react";
import type { ApiClient } from "../api/client";
import type {
  DiscoveryResult,
  LeadEvaluation,
  RejudgeEstimate,
  WebsiteCheck,
  WebsiteCheckValue,
  WebsiteEvaluationRubric,
  WebsiteScorecard,
} from "../types/domain";

const labels = {
  qualified: "Meets criteria",
  medium_fit: "Below review minimum",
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
  let label: string;
  let tone: string = status;
  if (status === "queued" || status === "running") {
    label = review?.verdict_stale
      ? status === "queued" ? "Re-review queued" : "Re-reviewing…"
      : status === "queued" ? "Evaluation queued" : "Evaluating…";
  } else if (review?.verdict_stale) {
    label = "Verdict out of date";
    tone = "medium_fit";
  } else if (review?.assessment) {
    label = labels[review.verdict];
    tone = review.verdict;
  } else if (review) {
    label = "Awaiting reassessment";
    tone = "insufficient_evidence";
  } else {
    label = "Evaluation failed";
  }
  return <span className={`lead-evaluation-badge is-${tone}`}>{label}</span>;
}

export type CheckOverrideHandler = (
  checkId: string,
  value: WebsiteCheckValue | null,
  evidence: string | null,
) => Promise<void>;

export type RejudgeHandlers = {
  estimate: () => Promise<RejudgeEstimate>;
  start: (confirmation: string) => Promise<void>;
};

export function LeadEvaluationDetail({ evaluation, onShowAttributes, rejudge }: {
  evaluation?: LeadEvaluation;
  onShowAttributes: () => void;
  rejudge?: RejudgeHandlers;
}) {
  if (!evaluation) {
    return <p className="lead-evaluation-empty">Waiting for a completed evaluation.</p>;
  }
  const { review, status, error } = evaluation;
  const busy = status === "queued" || status === "running";
  return (
    <section className="lead-evaluation-detail" aria-label="Lead evaluation">
      <header className="lead-evaluation-header">
        <LeadEvaluationBadge evaluation={evaluation} />
        {review?.checked_at ? <small>{new Date(review.checked_at).toLocaleDateString()}</small> : null}
      </header>
      {busy ? <p className="lead-evaluation-status" role="status">Scoring the available findings…</p> : null}
      {!busy && (status === "failed" || status === "dead_letter") ? (
        <p className="lead-evaluation-status" role="alert">{error || "The evaluation could not finish."}</p>
      ) : null}
      {review?.verdict_stale && !busy ? <StaleVerdict rejudge={rejudge} /> : null}
      {review?.assessment && !review.verdict_stale ? (
        <>
          <p>{review.reason}</p>
          <LeadAssessmentScores review={review} />
        </>
      ) : review && !review.verdict_stale && !busy ? (
        <p className="lead-evaluation-status">This result is awaiting evaluation under the current criteria.</p>
      ) : null}
      {review?.scorecard ? (
        <button type="button" className="secondary" onClick={onShowAttributes}>View website findings</button>
      ) : null}
    </section>
  );
}

function LeadAssessmentScores({ review }: { review: NonNullable<LeadEvaluation["review"]> }) {
  const assessment = review.assessment;
  if (!assessment) return null;
  const websiteSource = review.evidence.find((item) => item.key === "website_status");
  const reviewSource = review.evidence.find((item) => item.key === "google_review_count");
  const rating = review.evidence.find((item) => item.key === "google_rating")?.value;
  const reviewDetail = assessment.review_count == null
    ? "No current count available."
    : `${assessment.review_count} public reviews${typeof rating === "number" ? ` · ${rating} stars` : ""}`;
  const coverage = assessment.website_coverage;
  return (
    <dl className="lead-assessment-scores">
      <div>
        <dt>Website opportunity</dt>
        <dd>
          <strong>{assessment.website_score == null ? "Unknown" : `${assessment.website_score}/100`}</strong>
          <small>{assessment.website_detail}</small>
          {coverage != null ? (
            <small>{coverage}% score coverage · minimum {assessment.minimum_website_coverage}%</small>
          ) : <EvidenceSource item={websiteSource} />}
          <small>Minimum opportunity score {assessment.minimum_website_score}/100</small>
        </dd>
      </div>
      <div>
        <dt>Google reviews</dt>
        <dd>
          <strong>{assessment.review_points == null ? "Unknown" : `${assessment.review_points}/${assessment.minimum_reviews}`}</strong>
          <small>{reviewDetail} · minimum {assessment.minimum_reviews}</small>
          <EvidenceSource item={assessment.review_count != null ? reviewSource : undefined} />
        </dd>
      </div>
    </dl>
  );
}

function EvidenceSource({ item }: { item?: NonNullable<LeadEvaluation["review"]>["evidence"][number] }) {
  if (!item) return null;
  const provider = item.provider.replace(/_/g, " ");
  return (
    <small>
      {item.source_url ? <a href={item.source_url} target="_blank" rel="noreferrer">{provider}</a> : provider}
      {" · "}{new Date(item.observed_at).toLocaleDateString()}
    </small>
  );
}

function StaleVerdict({ rejudge }: { rejudge?: RejudgeHandlers }) {
  const [estimate, setEstimate] = useState<RejudgeEstimate | null>(null);
  const [working, setWorking] = useState(false);
  const [error, setError] = useState("");

  const run = async (step: () => Promise<void>) => {
    setWorking(true);
    setError("");
    try {
      await step();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not start the re-review.");
      setEstimate(null);
    } finally {
      setWorking(false);
    }
  };

  return (
    <div className="lead-evaluation-stale" role="status">
      <p>Findings were corrected after this verdict. It may be out of date.</p>
      {error ? <p role="alert">{error}</p> : null}
      {rejudge ? (
        estimate ? (
          <div className="dialog-actions">
            <span>Recalculate the verdict using the corrected findings.</span>
            <button className="secondary" type="button" disabled={working} onClick={() => setEstimate(null)}>Cancel</button>
            <button className="runbtn" type="button" disabled={working}
              onClick={() => void run(() => rejudge.start(estimate.confirmation))}>
              {working ? "Queuing…" : "Confirm"}
            </button>
          </div>
        ) : (
          <button className="secondary" type="button" disabled={working}
            onClick={() => void run(async () => setEstimate(await rejudge.estimate()))}>
            {working ? "Checking…" : "Recalculate verdict"}
          </button>
        )
      ) : null}
    </div>
  );
}

export function LeadEvaluationAttributes({
  api, websiteUrl, evaluation, onOverrideCheck,
}: {
  api: ApiClient;
  websiteUrl?: string | null;
  evaluation?: LeadEvaluation;
  onOverrideCheck?: CheckOverrideHandler;
}) {
  const scorecard = evaluation?.review?.scorecard;
  const busy = evaluation?.status === "queued" || evaluation?.status === "running";
  const needsRubric = Boolean(websiteUrl && !scorecard);
  const [rubric, setRubric] = useState<WebsiteEvaluationRubric | null>(null);
  const [rubricError, setRubricError] = useState(false);
  const [revision, setRevision] = useState(0);

  useEffect(() => {
    if (!needsRubric || rubric) return;
    let canceled = false;
    api.getWebsiteEvaluationRubric().then(
      (result) => { if (!canceled) setRubric(result); },
      () => { if (!canceled) setRubricError(true); },
    );
    return () => { canceled = true; };
  }, [api, needsRubric, revision, rubric]);

  return (
    <section className="lead-evaluation-attributes" aria-label="Website evaluation attributes">
      <header className="lead-attributes-header">
        <h3>Website checks</h3>
      </header>
      {busy && evaluation ? <LeadEvaluationBadge evaluation={evaluation} /> : null}
      {scorecard ? (
        <>
          {scorecard.summary.site_score != null ? <WebsiteScoreSummary scorecard={scorecard} /> : null}
          <WebsiteFindingsView scorecard={scorecard} onOverrideCheck={busy ? undefined : onOverrideCheck} />
        </>
      ) : !websiteUrl ? (
        <p className="lead-evaluation-empty">No website URL is on file.</p>
      ) : rubric ? (
        <>
          <p className="lead-evaluation-empty">Findings appear here after evaluation.</p>
          {rubric.categories.map((category, index) => (
            <details key={category.key} className="website-scorecard-category" open={index === 0 || undefined}>
              <summary>{category.label}</summary>
              <ul>
                {category.checks.map((check) => (
                  <li key={check.id} className="website-check">
                    <strong>{check.label}</strong>
                    <small>{check.pass_rule}</small>
                  </li>
                ))}
              </ul>
            </details>
          ))}
        </>
      ) : rubricError ? (
        <p className="lead-evaluation-empty" role="alert">
          Website checks couldn’t be loaded.{" "}
          <button type="button" className="secondary" onClick={() => {
            setRubricError(false);
            setRevision((value) => value + 1);
          }}>Retry</button>
        </p>
      ) : (
        <p className="lead-evaluation-empty" role="status">Loading website checks…</p>
      )}
    </section>
  );
}

const VALUE_LABELS: Record<WebsiteCheckValue, string> = {
  pass: "Pass",
  partial: "Partial",
  fail: "Fail",
  unknown: "Unknown",
};

function effectiveValue(check: WebsiteCheck): WebsiteCheckValue {
  return check.override?.value || check.value;
}

function formatPoints(value: number) {
  return Number.isInteger(value) ? String(value) : value.toFixed(1);
}

function WebsiteScoreSummary({ scorecard }: { scorecard: WebsiteScorecard }) {
  const { summary } = scorecard;
  return (
    <section className="website-scorecard" aria-label="Website score summary">
      <header className="website-scorecard-summary">
        <div>
          <small>Website score</small>
          <strong>{summary.site_score ?? "–"}<span>/100</span></strong>
        </div>
        <dl>
          <div><dt>Coverage</dt><dd>{summary.coverage}%</dd></div>
          <div><dt>Average</dt><dd>{summary.average == null ? "–" : `${summary.average}%`}</dd></div>
          <div><dt>Opportunity</dt><dd>{summary.opportunity ?? "–"}</dd></div>
        </dl>
      </header>
      <small className="website-scorecard-meta">
        The lead evaluation uses the opportunity score when enough checks are available.
      </small>

      <ul className="website-scorecard-categories">
        {summary.categories.map((category) => (
          <li key={category.key}>
            <span>{category.label}</span>
            {category.percent == null ? (
              <em>Not enough data</em>
            ) : (
              <>
                <meter min={0} max={100} value={category.percent} aria-label={`${category.label} ${category.percent}%`} />
                <b>{formatPoints(category.score ?? 0)}/{category.weight}</b>
              </>
            )}
          </li>
        ))}
      </ul>

      {summary.email_facts.length ? (
        <div className="website-scorecard-facts">
          <h4>What to fix</h4>
          <ul>
            {summary.email_facts.slice(0, 6).map((fact) => (
              <li key={fact.id}>
                <strong>{fact.label}</strong> <span>−{formatPoints(fact.points_lost)} pts</span>
                <small>{fact.evidence}</small>
              </li>
            ))}
          </ul>
        </div>
      ) : null}
    </section>
  );
}

function WebsiteFindingsView({ scorecard, onOverrideCheck }: {
  scorecard: WebsiteScorecard;
  onOverrideCheck?: CheckOverrideHandler;
}) {
  return (
    <>
      {scorecard.summary.categories.map((category, index) => {
        const checks = scorecard.checks.filter((check) => check.category === category.key);
        const observed = checks.filter((check) => effectiveValue(check) !== "unknown").length;
        return (
          <details key={category.key} className="website-scorecard-category" open={index === 0 || undefined}>
            <summary>
              {category.label}
              <span>{observed}/{checks.length} assessed</span>
            </summary>
            <ul>
              {checks.map((check) => (
                <WebsiteCheckRow key={check.id} check={check} onOverrideCheck={onOverrideCheck} />
              ))}
            </ul>
          </details>
        );
      })}
      <small className="website-scorecard-meta">
        {scorecard.captured_at ? `Captured ${new Date(scorecard.captured_at).toLocaleDateString()} · ` : ""}
        Checklist {scorecard.rubric_version}
      </small>
    </>
  );
}

function WebsiteCheckRow({ check, onOverrideCheck }: { check: WebsiteCheck; onOverrideCheck?: CheckOverrideHandler }) {
  const [draft, setDraft] = useState<{ value: WebsiteCheckValue; evidence: string } | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const value = effectiveValue(check);
  const needsEvidence = draft !== null && draft.value !== "unknown";

  const save = async (nextValue: WebsiteCheckValue | null, evidence: string | null) => {
    if (!onOverrideCheck) return;
    setSaving(true);
    setError("");
    try {
      await onOverrideCheck(check.id, nextValue, evidence);
      setDraft(null);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not save the correction.");
    } finally {
      setSaving(false);
    }
  };

  return (
    <li className={`website-check is-${value}`}>
      <div className="website-check-head">
        <strong>{check.label}</strong>
        <span className={`website-check-value is-${value}`}>
          {VALUE_LABELS[value]}
          {value !== "unknown" && check.points > 0
            ? ` · ${formatPoints(check.points * (value === "pass" ? 1 : value === "partial" ? 0.5 : 0))}/${check.points} pts`
            : ""}
        </span>
      </div>
      {check.override ? (
        <>
          <p>{check.override.evidence || "No reason given."}</p>
          <small>
            Corrected{check.override.at ? ` ${new Date(check.override.at).toLocaleDateString()}` : ""}
            {" · original finding: "}{VALUE_LABELS[check.value]}
            {check.evidence || check.reason ? ` — ${check.evidence || check.reason}` : ""}
            {` (${check.source === "llm" ? "AI" : "Code"})`}
          </small>
        </>
      ) : (
        <>
          <p>{check.evidence || check.reason}</p>
          <small>
            {check.source === "llm" ? "AI" : "Code"}
            {check.inspected ? ` · inspected: ${check.inspected}` : ""}
            {" · Pass: "}{check.rule.pass}
          </small>
        </>
      )}
      {onOverrideCheck ? (
        draft ? (
          <form
            className="website-check-correction"
            onSubmit={(event) => {
              event.preventDefault();
              if (needsEvidence && draft.evidence.trim().length < 3) {
                setError("Add what you saw, so the correction has its own evidence.");
                return;
              }
              void save(draft.value, draft.evidence.trim() || null);
            }}
          >
            <select
              aria-label={`Corrected result for ${check.label}`}
              value={draft.value}
              onChange={(event) => setDraft({ ...draft, value: event.target.value as WebsiteCheckValue })}
            >
              <option value="pass">Pass</option>
              {check.rule.partial ? <option value="partial">Partial</option> : null}
              <option value="fail">Fail</option>
              <option value="unknown">Unknown</option>
            </select>
            <textarea
              aria-label={`Evidence for ${check.label}`}
              maxLength={300}
              placeholder={needsEvidence ? "What you saw (required), e.g. 'all six photos are iStock images'" : "Why it can't be told (optional)"}
              rows={2}
              value={draft.evidence}
              onChange={(event) => setDraft({ ...draft, evidence: event.target.value })}
            />
            <div className="dialog-actions">
              <button className="secondary" type="button" disabled={saving} onClick={() => { setDraft(null); setError(""); }}>Cancel</button>
              <button className="runbtn" type="submit" disabled={saving}>{saving ? "Saving…" : "Save correction"}</button>
            </div>
          </form>
        ) : (
          <div className="website-check-actions">
            <button className="link-button" type="button" disabled={saving}
              onClick={() => setDraft({ value: check.override?.value || check.value, evidence: "" })}>
              Correct
            </button>
            {check.override ? (
              <button className="link-button" type="button" disabled={saving} onClick={() => void save(null, null)}>
                Restore original
              </button>
            ) : null}
          </div>
        )
      ) : null}
      {error ? <p role="alert">{error}</p> : null}
    </li>
  );
}
