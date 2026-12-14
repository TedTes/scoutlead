import { ChevronDown } from "lucide-react";
import { useId, type ReactNode } from "react";

export function IntegrationRow({ details, description, disabled, expanded = false, logo, logoTone, onToggle, status, statusTone = "off", title }: {
  details?: ReactNode;
  description: string;
  disabled?: boolean;
  expanded?: boolean;
  logo: string;
  logoTone: "anthropic" | "gmail";
  onToggle?: () => void;
  status: string;
  statusTone?: "off" | "on" | "warning";
  title: string;
}) {
  const detailsId = useId();
  const summary = (
    <>
      <span className={`integration-logo ${logoTone}`} aria-hidden="true">{logo}</span>
      <span className="integration-main">
        <span className="integration-name">
          <strong>{title}</strong>
          <span className={`integration-status ${statusTone}`}>{status}</span>
        </span>
        <span className="integration-description">{description}</span>
      </span>
    </>
  );

  return (
    <section className="integration-row" aria-label={title}>
      {onToggle ? (
        <button className="integration-summary" type="button" aria-expanded={expanded} aria-controls={detailsId}
          disabled={disabled} onClick={onToggle}>
          {summary}
          <ChevronDown className="integration-caret" size={16} aria-hidden="true" />
        </button>
      ) : <div className="integration-summary">{summary}</div>}
      {onToggle ? (
        <div id={detailsId} className="integration-expansion" data-expanded={expanded} aria-hidden={!expanded}
          ref={(element) => { if (element) element.inert = !expanded; }}>
          <div className="integration-expansion-clip">
            <div className="integration-details">{details}</div>
          </div>
        </div>
      ) : null}
    </section>
  );
}
