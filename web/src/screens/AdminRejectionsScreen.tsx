import { ChevronLeft, ChevronRight, Search } from "lucide-react";
import { useEffect, useState } from "react";
import type { ApiClient } from "../api/client";
import type { AdminRejectionState } from "../types/domain";
import { formatDate } from "../utils/format";

const decisions: Record<AdminRejectionState, string> = {
  not_qualified: "Did not qualify",
  medium_fit: "Below review minimum",
  insufficient_evidence: "Evidence incomplete",
  dismissed: "Dismissed by user",
  closed: "Business closed",
};

export function AdminRejectionsScreen({ api }: { api: ApiClient }) {
  const [search, setSearch] = useState("");
  const [state, setState] = useState<AdminRejectionState | "">("");
  const [page, setPage] = useState(1);
  const [result, setResult] = useState<Awaited<ReturnType<ApiClient["getAdminRejections"]>> | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    let active = true;
    setResult(null);
    setError("");
    const timer = window.setTimeout(() => {
      void api.getAdminRejections(search, state, page).then((value) => {
        if (active) setResult(value);
      }).catch((cause) => {
        if (active) setError(cause instanceof Error ? cause.message : "Could not load decisions.");
      });
    }, 180);
    return () => { active = false; window.clearTimeout(timer); };
  }, [api, search, state, page]);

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
    <div className="admin-table-pane">
      <table className="admin-business-table admin-review-table">
        <thead><tr><th>Business</th><th>Decision</th><th>Reason</th><th>Recorded</th></tr></thead>
        <tbody>
          {result?.items.map((item) => <tr key={`${item.state}:${item.id}`}>
            <td><strong>{item.business_name}</strong><span>{[item.market, item.workspace].filter(Boolean).join(" · ")}</span></td>
            <td><strong>{decisions[item.state]}</strong>{!item.current ? <span>Past evaluation</span> : null}</td>
            <td>{item.reason || "No reason recorded"}
              {item.state === "medium_fit" && item.review_count != null && item.minimum_reviews != null
                ? <span>{item.review_count} Google reviews · minimum {item.minimum_reviews}</span> : null}
            </td>
            <td>{formatDate(item.decided_at)}</td>
          </tr>)}
          {!error && !result?.items.length ? <tr><td className="admin-empty" colSpan={4}>
            {result ? "No decisions match these filters." : "Loading decisions…"}
          </td></tr> : null}
        </tbody>
      </table>
      {result ? <footer className="admin-pagination">
        <span>{result.total.toLocaleString()} decisions</span>
        <div>
          <button type="button" title="Previous page" disabled={page === 1} onClick={() => setPage(page - 1)}><ChevronLeft size={15} /></button>
          <button type="button" title="Next page" disabled={page * result.page_size >= result.total} onClick={() => setPage(page + 1)}><ChevronRight size={15} /></button>
        </div>
      </footer> : null}
    </div>
  </section>;
}
