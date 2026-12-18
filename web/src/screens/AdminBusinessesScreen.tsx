import { useState } from "react";
import type { ApiClient } from "../api/client";
import { AdminDataScreen } from "./AdminDataScreen";
import { AdminRejectionsScreen } from "./AdminRejectionsScreen";
import "./AdminHealth.css";

/** The shared business list, with the businesses ScoutLead turned down as a second tab. */
export function AdminBusinessesScreen({ api }: { api: ApiClient }) {
  const [tab, setTab] = useState<"all" | "rejected">("all");
  return (
    <div className="admin-businesses">
      <nav className="admin-businesses-tabs" aria-label="Businesses">
        <button aria-pressed={tab === "all"} className={tab === "all" ? "is-active" : ""} type="button" onClick={() => setTab("all")}>
          All businesses
        </button>
        <button aria-pressed={tab === "rejected"} className={tab === "rejected" ? "is-active" : ""} type="button" onClick={() => setTab("rejected")}>
          Rejected
        </button>
      </nav>
      <div className="admin-businesses-body">
        {tab === "all" ? <AdminDataScreen api={api} /> : <AdminRejectionsScreen api={api} />}
      </div>
    </div>
  );
}
