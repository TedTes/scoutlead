import { Building2, PlugZap, Search, Settings, ShieldCheck, Sparkles, Tags, type LucideIcon } from "lucide-react";
import { useMemo, useState, type ReactNode } from "react";
import { ApiClient } from "../api/client";
import { getApiBaseUrl, getStaticApiToken } from "../config/env";
import { AdminAISettingsScreen } from "../screens/AdminAISettingsScreen";
import { AdminBusinessesScreen } from "../screens/AdminBusinessesScreen";
import { AdminSearchesScreen } from "../screens/AdminSearchesScreen";
import { AdminSettingsScreen } from "../screens/AdminSettingsScreen";
import { AdminSignalsScreen } from "../screens/AdminSignalsScreen";
import { AdminSourcesScreen } from "../screens/AdminSourcesScreen";
import { ToastProvider } from "../shared-ui";

type AdminAppProps = {
  accountSlot?: ReactNode;
  adminEmail?: string;
  getAuthToken?: () => Promise<string | null>;
};

type AdminView = "sources" | "searches" | "businesses" | "attributes" | "ai" | "settings";

const SECTIONS: Array<{ id: AdminView; label: string; icon: LucideIcon }> = [
  { id: "sources", label: "Sources", icon: PlugZap },
  { id: "searches", label: "Searches", icon: Search },
  { id: "businesses", label: "Businesses", icon: Building2 },
  { id: "attributes", label: "Attributes", icon: Tags },
  { id: "ai", label: "AI spending", icon: Sparkles },
  { id: "settings", label: "Settings", icon: Settings },
];

export function AdminApp({ accountSlot, adminEmail, getAuthToken }: AdminAppProps) {
  const [view, setView] = useState<AdminView>("sources");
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
            {SECTIONS.map(({ id, label, icon: Icon }) => (
              <button className={view === id ? "active" : ""} key={id} title={label} type="button" onClick={() => setView(id)}>
                <Icon size={15} /><span>{label}</span>
              </button>
            ))}
            <div className="admin-sidebar-account">
              {accountSlot}
              {adminEmail ? <span title={adminEmail}>{adminEmail}</span> : null}
            </div>
          </nav>
          <main className="admin-shell-main">
            {view === "sources" && <AdminSourcesScreen api={api} />}
            {view === "searches" && <AdminSearchesScreen api={api} />}
            {view === "businesses" && <AdminBusinessesScreen api={api} />}
            {view === "attributes" && <AdminSignalsScreen api={api} />}
            {view === "ai" && <AdminAISettingsScreen api={api} />}
            {view === "settings" && <AdminSettingsScreen api={api} />}
          </main>
        </div>
      </div>
    </ToastProvider>
  );
}
