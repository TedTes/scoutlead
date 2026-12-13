import { Boxes, CreditCard, Download, Plug, Sparkles } from "lucide-react";
import { BillingPlan } from "../billing/BillingScreen";
import { WorkspaceAIModelSettings } from "../components/WorkspaceAIModelSettings";
import { useAppData } from "../state/app-data";
import { IntegrationsScreen } from "./IntegrationsScreen";
import { ManageProductsScreen } from "./ManageProductsScreen";
import { WorkspaceUsage } from "./WorkspaceUsage";

export const settingsSections = [
  { id: "products", label: "Manage products", icon: Boxes },
  { id: "integrations", label: "Integrations", icon: Plug },
  { id: "models", label: "AI models", icon: Sparkles },
  { id: "billing", label: "Billing and usage", icon: CreditCard },
  { id: "export", label: "Export workspace", icon: Download },
] as const;

export type SettingsSection = typeof settingsSections[number]["id"];

export function AccountSettingsScreen({
  section, onSelect, onAddProduct, onProductSettings, onExport, canExport,
}: {
  section: SettingsSection;
  onSelect: (section: SettingsSection) => void;
  onAddProduct: () => void;
  onProductSettings: (productId: string) => void;
  onExport: () => void;
  canExport: boolean;
}) {
  const { territoryApi } = useAppData();

  return (
    <section className="account-settings-layout">
      <nav className="account-settings-nav" aria-label="Settings sections">
        {settingsSections.map(({ id, label, icon: Icon }) => (
          <button type="button" key={id} aria-current={section === id ? "page" : undefined}
            onClick={() => onSelect(id)}>
            <Icon size={16} aria-hidden="true" /> {label}
          </button>
        ))}
      </nav>
      <div className="account-settings-content">
        {section === "products" ? <ManageProductsScreen onAdd={onAddProduct} onSettings={onProductSettings} /> : null}
        {section === "integrations" ? <><h1>Integrations</h1><IntegrationsScreen /></> : null}
        {section === "models" ? <><h1>AI models</h1><WorkspaceAIModelSettings api={territoryApi} /></> : null}
        {section === "billing" ? (
          <>
            <h1>Billing and usage</h1>
            <BillingPlan api={territoryApi} />
            <WorkspaceUsage api={territoryApi} />
          </>
        ) : null}
        {section === "export" ? (
          <>
            <h1>Export workspace</h1>
            <div className="account-export">
              <p>Download leads across all products, including shortlisted, contacted, and dismissed businesses.</p>
              <button className="runbtn" type="button" disabled={!canExport} onClick={onExport}>
                <Download size={15} aria-hidden="true" /> Export workspace
              </button>
              {!canExport ? <small>No businesses to export yet.</small> : null}
            </div>
          </>
        ) : null}
      </div>
    </section>
  );
}
