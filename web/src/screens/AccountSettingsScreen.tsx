import { Boxes, CreditCard, Download, Plug, Sparkles } from "lucide-react";
import { BillingPlan } from "../billing/BillingScreen";
import { WorkspaceAIModelSettings } from "../components/WorkspaceAIModelSettings";
import { useAppData } from "../state/app-data";
import { IntegrationsScreen } from "./IntegrationsScreen";
import { ManageProductsScreen } from "./ManageProductsScreen";
import { WorkspaceUsage } from "./WorkspaceUsage";

export const settingsSections = [
  { id: "products", label: "Manage products", icon: Boxes },
  { id: "integrations", label: "Tools", icon: Plug },
  { id: "models", label: "AI models", icon: Sparkles },
  { id: "billing", label: "Billing and usage", icon: CreditCard },
] as const;

export type SettingsSection = typeof settingsSections[number]["id"];

export function AccountSettingsNavigation({ section, onSelect, onExport }: {
  section: SettingsSection;
  onSelect: (section: SettingsSection) => void;
  onExport: () => void;
}) {
  return (
    <nav className="account-settings-nav" aria-label="Settings sections">
      {settingsSections.map(({ id, label, icon: Icon }) => (
        <button type="button" key={id} aria-current={section === id ? "page" : undefined}
          onClick={() => onSelect(id)}>
          <Icon size={16} aria-hidden="true" /> {label}
        </button>
      ))}
      <button className="account-settings-export" type="button" onClick={onExport}>
        <Download size={16} aria-hidden="true" /> Export workspace
      </button>
    </nav>
  );
}

export function AccountSettingsScreen({ section }: { section: SettingsSection }) {
  const { territoryApi } = useAppData();
  const sectionLabel = settingsSections.find(({ id }) => id === section)?.label;

  return (
    <section className="account-settings-content" aria-label={sectionLabel}>
      {section === "products" ? <ManageProductsScreen /> : null}
      {section === "integrations" ? <IntegrationsScreen /> : null}
      {section === "models" ? <WorkspaceAIModelSettings api={territoryApi} /> : null}
      {section === "billing" ? (
        <>
          <BillingPlan api={territoryApi} compact />
          <WorkspaceUsage api={territoryApi} />
        </>
      ) : null}
    </section>
  );
}
