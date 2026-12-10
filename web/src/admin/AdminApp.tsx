import { Activity, Database, ListChecks, ListX, MessageSquareText, ShieldCheck, Sparkles } from "lucide-react";
import { useMemo, useState, type ReactNode } from "react";
import { ApiClient } from "../api/client";
import { getApiBaseUrl, getStaticApiToken } from "../config/env";
import { AdminDataScreen } from "../screens/AdminDataScreen";
import { AdminDataJobsScreen } from "../screens/AdminDataJobsScreen";
import { AdminAISettingsScreen } from "../screens/AdminAISettingsScreen";
import { AdminSignalsScreen } from "../screens/AdminSignalsScreen";
import { AdminOutreachPlaybooksScreen } from "../screens/AdminOutreachPlaybooksScreen";
import { AdminRejectionsScreen } from "../screens/AdminRejectionsScreen";
import { ToastProvider } from "../shared-ui";

type AdminAppProps = {
  accountSlot?: ReactNode;
  adminEmail?: string;
  getAuthToken?: () => Promise<string | null>;
};

export function AdminApp({ accountSlot, adminEmail, getAuthToken }: AdminAppProps) {
  const [view, setView] = useState<"businesses" | "rejected" | "jobs" | "signals" | "outreach" | "ai">("businesses");
  const api = useMemo(
    () => new ApiClient({
      baseUrl: getApiBaseUrl(),
      token: getStaticApiToken(),
      getToken: getAuthToken,
    }),
    [getAuthToken],
  );

  return (
    <ToastProvider>
      <div className="admin-shell">
        <header className="admin-shell-header">
          <a className="admin-shell-brand" href="/" aria-label="ScoutLead home">
            <span className="admin-shell-mark">S</span>
            <span>
              <strong>ScoutLead Admin</strong>
              <small><ShieldCheck size={11} /> Data stewardship</small>
            </span>
          </a>
          <div className="admin-shell-page-header" id="admin-page-header" />
        </header>
        <div className="admin-shell-layout">
          <nav className="admin-section-nav" aria-label="Admin sections">
            <button className={view === "businesses" ? "active" : ""} title="Leads" type="button" onClick={() => setView("businesses")}><ListChecks size={15} /><span>Leads</span></button>
            <button className={view === "rejected" ? "active" : ""} title="Rejected" type="button" onClick={() => setView("rejected")}><ListX size={15} /><span>Rejected</span></button>
            <button className={view === "jobs" ? "active" : ""} title="Collection" type="button" onClick={() => setView("jobs")}><Database size={15} /><span>Collection</span></button>
            <button className={view === "signals" ? "active" : ""} title="Attributes" type="button" onClick={() => setView("signals")}><Activity size={15} /><span>Attributes</span></button>
            <button className={view === "outreach" ? "active" : ""} title="Outreach" type="button" onClick={() => setView("outreach")}><MessageSquareText size={15} /><span>Outreach</span></button>
            <button className={view === "ai" ? "active" : ""} title="AI spending" type="button" onClick={() => setView("ai")}><Sparkles size={15} /><span>AI spending</span></button>
            <div className="admin-sidebar-account">
              {accountSlot}
              {adminEmail ? <span title={adminEmail}>{adminEmail}</span> : null}
            </div>
          </nav>
          <main className="admin-shell-main">
            {view === "businesses" && <AdminDataScreen api={api} />}
            {view === "rejected" && <AdminRejectionsScreen api={api} />}
            {view === "jobs" && <AdminDataJobsScreen api={api} />}
            {view === "signals" && <AdminSignalsScreen api={api} />}
            {view === "outreach" && <AdminOutreachPlaybooksScreen api={api} />}
            {view === "ai" && <AdminAISettingsScreen api={api} />}
          </main>
        </div>
      </div>
    </ToastProvider>
  );
}
