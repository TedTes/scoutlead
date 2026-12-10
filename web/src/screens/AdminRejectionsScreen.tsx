import { ChevronLeft, ChevronRight, Search, X } from "lucide-react";
import { useEffect, useId, useRef, useState } from "react";
import type { ApiClient } from "../api/client";
import type { AdminRejection, AdminRejectionState } from "../types/domain";
import { formatDate } from "../utils/format";

const decisions: Record<AdminRejectionState, string> = {
  not_qualified: "Did not qualify",
  medium_fit: "Below review minimum",
  insufficient_evidence: "Evidence incomplete",
  dismissed: "Dismissed by user",
  closed: "Business closed",
};

const decisionKey = (item: AdminRejection) => `${item.state}:${item.id}`;

export function AdminRejectionsScreen({ api }: { api: ApiClient }) {
  const [search, setSearch] = useState("");
  const [state, setState] = useState<AdminRejectionState | "">("");
  const [page, setPage] = useState(1);
  const [result, setResult] = useState<Awaited<ReturnType<ApiClient["getAdminRejections"]>> | null>(null);
  const [error, setError] = useState("");
  const [selectedKey, setSelectedKey] = useState("");
  const panelId = useId();
  const titleRef = useRef<HTMLHeadingElement>(null);
  const selectedButton = useRef<HTMLButtonElement | null>(null);
  const selected = result?.items.find((item) => decisionKey(item) === selectedKey);

  useEffect(() => {
    let active = true;
    setResult(null);
    setError("");
    setSelectedKey("");
    const timer = window.setTimeout(() => {
      void api.getAdminRejections(search, state, page).then((value) => {
        if (active) setResult(value);
      }).catch((cause) => {
        if (active) setError(cause instanceof Error ? cause.message : "Could not load decisions.");
      });
    }, 180);
    return () => { active = false; window.clearTimeout(timer); };
  }, [api, search, state, page]);

  useEffect(() => {
    if (selected) titleRef.current?.focus();
  }, [selected]);

  const closePanel = () => {
    setSelectedKey("");
    window.requestAnimationFrame(() => selectedButton.current?.focus());
  };

  return <section className="admin-data-screen">
    <div className="admin-toolbar">
      <label className="admin-search">
        <Search size={15} />
        <input aria-label="Search rejected businesses" placeholder="Search businesses" value={search}
          onChange={(event) => { setSearch(event.target.value); setPage(1); }} />
      </label>
      <select aria-label="Filter by decision" value={state} onChange={(event) => {
        setState(event.target.value as AdminRejectionState | "");
        setPage(1);
      }}>
        <option value="">All decisions</option>
        {Object.entries(decisions).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
      </select>
    </div>
    {error ? <p className="admin-error" role="alert">{error}</p> : null}
    <div className={`admin-workspace admin-rejections-workspace${selected ? " has-selection" : ""}`}>
      <div className="admin-table-pane">
        <ul className="admin-rejection-list" aria-label="Rejected businesses">
          {result?.items.map((item) => {
            const key = decisionKey(item);
            return <li key={key}>
              <button type="button" aria-controls={panelId} aria-pressed={selectedKey === key} onClick={(event) => {
                selectedButton.current = event.currentTarget;
                setSelectedKey(key);
              }}>
                <strong>{item.business_name}</strong>
                <span>{[decisions[item.state], item.market].filter(Boolean).join(" · ")}</span>
              </button>
            </li>;
          })}
        </ul>
        {!error && !result?.items.length ? <p className="admin-empty" role="status">
          {result ? "No decisions match these filters." : "Loading decisions…"}
        </p> : null}
        {result ? <footer className="admin-pagination">
          <span>{result.total.toLocaleString()} decisions</span>
          <div>
            <button type="button" aria-label="Previous page" disabled={page === 1} onClick={() => setPage(page - 1)}><ChevronLeft size={15} /></button>
            <button type="button" aria-label="Next page" disabled={page * result.page_size >= result.total} onClick={() => setPage(page + 1)}><ChevronRight size={15} /></button>
          </div>
        </footer> : null}
      </div>
      {selected ? (
        <aside className="admin-inspector admin-rejection-inspector" id={panelId} aria-labelledby={`${panelId}-title`}
          onKeyDown={(event) => { if (event.key === "Escape") closePanel(); }}>
          <header>
            <div>
              <h2 id={`${panelId}-title`} ref={titleRef} tabIndex={-1}>{selected.business_name}</h2>
              {selected.market ? <p>{selected.market}</p> : null}
            </div>
            <button type="button" className="admin-icon-button" aria-label="Close decision details" title="Close decision details" onClick={closePanel}>
              <X size={16} />
            </button>
          </header>
          <div className="admin-inspector-content admin-rejection-details">
            <div>
              <strong>{decisions[selected.state]}</strong>
              {!selected.current ? <span>Past evaluation</span> : null}
            </div>
            <section aria-label="Recorded reason">
              <h3>Reason</h3>
              <p>{selected.reason?.trim() || "No reason recorded"}</p>
            </section>
            <dl>
              {selected.review_count != null ? <div>
                <dt>Google reviews</dt>
                <dd>{selected.review_count.toLocaleString()}{selected.minimum_reviews != null ? ` · minimum ${selected.minimum_reviews}` : ""}</dd>
              </div> : null}
              {selected.workspace ? <div><dt>Workspace</dt><dd>{selected.workspace}</dd></div> : null}
              <div><dt>Recorded</dt><dd><time dateTime={selected.decided_at}>{formatDate(selected.decided_at)}</time></dd></div>
            </dl>
          </div>
        </aside>
      ) : <aside className="admin-inspector is-empty" id={panelId}>Select a business to view its decision.</aside>}
    </div>
  </section>;
}
