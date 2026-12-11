import { WebsiteFindingsList } from "../components/LeadWebsiteEvaluation";
import { ChevronLeft, ChevronRight, ExternalLink, Search, X } from "lucide-react";
import { useEffect, useId, useRef, useState } from "react";
import type { ApiClient } from "../api/client";
import type { AdminRejection, AdminRejectionState } from "../types/domain";
import { formatDate } from "../utils/format";

const decisions: Record<AdminRejectionState, string> = {
  not_qualified: "Did not qualify",
  medium_fit: "Medium fit",
  insufficient_evidence: "Evidence incomplete",
  dismissed: "Dismissed by user",
  closed: "Business closed",
};

const decisionKey = (item: AdminRejection) => `${item.state}:${item.id}`;

function decisionLabel(item: AdminRejection) {
  if (item.state === "medium_fit" && item.review_count != null && item.minimum_reviews != null
    && item.review_count < item.minimum_reviews) return "Below review minimum";
  return decisions[item.state];
}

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
                <span>{[decisionLabel(item), item.market].filter(Boolean).join(" · ")}</span>
              </button>
            </li>;
          })}
        </ul>
        {!error && !result?.items.length ? <p className="admin-empty" role="status">
          {result ? "No decisions match these filters." : "Loading decisions…"}
        </p> : null}
        {result ? <footer className="admin-pagination">
          <span>{result.total.toLocaleString()} {result.total === 1 ? "decision" : "decisions"}</span>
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
            <SavedListing item={selected} />
            <div>
              <strong>{decisionLabel(selected)}</strong>
              {!selected.current ? <span>Past evaluation</span> : null}
            </div>
            <section aria-label="Recorded reason">
              <h3>Reason</h3>
              <p>{selected.reason?.trim() || "No reason recorded"}</p>
            </section>
            <WebsiteFindingsList findings={selected.website_findings ?? []} />
            <dl>
              {selected.review_count != null ? <div>
                <dt>Reviews at evaluation</dt>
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

function SavedListing({ item }: { item: AdminRejection }) {
  const place = item.google_places;
  const reviews = [
    place?.rating != null ? `${place.rating.toLocaleString()} stars` : null,
    place?.review_count != null ? `${place.review_count.toLocaleString()} reviews` : null,
  ].filter(Boolean).join(" · ");
  const website = item.website_url && item.website_url !== place?.website_url ? item.website_url : null;
  const address = place?.address ? null : item.address;
  const phone = place?.phone ? null : item.phone;
  return <>
    <section className="admin-rejection-profile" aria-label="Saved Google Places listing">
      <header>
        <h3>Google Places</h3>
        {place?.observed_at ? <small>Saved {formatDate(place.observed_at)}</small> : null}
      </header>
      {place ? <dl>
        {place.name && place.name !== item.business_name ? <div><dt>Name</dt><dd>{place.name}</dd></div> : null}
        <div><dt>Website</dt><dd>{place.website_url ? <ExternalListingLink url={place.website_url} /> : "No website in saved listing"}</dd></div>
        {place.maps_url ? <div><dt>Google Maps</dt><dd><ExternalListingLink url={place.maps_url} label="Open listing" /></dd></div> : null}
        {place.address ? <div><dt>Address</dt><dd>{place.address}</dd></div> : null}
        {place.phone ? <div><dt>Phone</dt><dd>{place.phone}</dd></div> : null}
        {place.business_status ? <div><dt>Business status</dt><dd className="admin-place-status">{place.business_status.toLowerCase().replace(/_/g, " ")}</dd></div> : null}
        <div><dt>Google reviews</dt><dd>{reviews || "Not in saved listing"}</dd></div>
        {place.categories.length ? <div><dt>Categories</dt><dd>{place.categories.map((category) => category.replace(/_/g, " ")).join(", ")}</dd></div> : null}
      </dl> : <p>No Google Places result is saved for this business.</p>}
    </section>
    {website || address || phone ? <section className="admin-rejection-profile" aria-label="Business record">
      <h3>Business record</h3>
      <dl>
        {website ? <div><dt>Website on file</dt><dd><ExternalListingLink url={website} /></dd></div> : null}
        {address ? <div><dt>Address on file</dt><dd>{address}</dd></div> : null}
        {phone ? <div><dt>Phone on file</dt><dd>{phone}</dd></div> : null}
      </dl>
    </section> : null}
  </>;
}

function ExternalListingLink({ url, label }: { url: string; label?: string }) {
  return <a href={url} target="_blank" rel="noreferrer">{label || url}<ExternalLink size={11} aria-hidden="true" /></a>;
}
