import { useState } from "react";
import { BillingPlan } from "../billing/BillingScreen";
import { accountSections, type AccountSection } from "../components/AccountMenu";
import { WorkspaceAIModelSettings } from "../components/WorkspaceAIModelSettings";
import { useAppData } from "../state/app-data";
import { IntegrationsScreen } from "./IntegrationsScreen";
import { ManageProductsScreen } from "./ManageProductsScreen";
import { WorkspaceUsage } from "./WorkspaceUsage";

export function AccountSettingsScreen({
  section, name, email, onSelect, onAddProduct, onProductSettings, onManageProfile, onSignOut,
}: {
  section: AccountSection;
  name?: string;
  email?: string;
  onSelect: (section: AccountSection) => void;
  onAddProduct: () => void;
  onProductSettings: (productId: string) => void;
  onManageProfile?: () => void;
  onSignOut?: () => Promise<unknown>;
}) {
  const { territoryApi } = useAppData();
  const [signingOut, setSigningOut] = useState(false);
  const [error, setError] = useState("");

  const signOut = async () => {
    setSigningOut(true);
    setError("");
    try {
      await onSignOut?.();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not sign out.");
      setSigningOut(false);
    }
  };

  return (
    <section className="account-settings-layout">
      <nav className="account-settings-nav" aria-label="Account settings">
        {accountSections.map(({ id, label, icon: Icon }) => (
          <button type="button" key={id} aria-current={section === id ? "page" : undefined}
            onClick={() => onSelect(id)}>
            <Icon size={16} aria-hidden="true" /> {label}
          </button>
        ))}
      </nav>
      <div className="account-settings-content">
        {section === "products" ? <ManageProductsScreen onAdd={onAddProduct} onSettings={onProductSettings} /> : null}
        {section === "integrations" ? <><h1>Integrations</h1><IntegrationsScreen /></> : null}
        {section === "models" ? <><h1>AI models</h1><WorkspaceAIModelSettings api={territoryApi} showHeading={false} /></> : null}
        {section === "billing" ? (
          <>
            <h1>Billing and usage</h1>
            <BillingPlan api={territoryApi} />
            <WorkspaceUsage api={territoryApi} />
          </>
        ) : null}
        {section === "account" ? (
          <>
            <h1>Account</h1>
            <dl className="account-profile">
              {name ? <div><dt>Name</dt><dd>{name}</dd></div> : null}
              <div><dt>Sign-in email</dt><dd>{email || "Local session"}</dd></div>
            </dl>
            <div className="account-product-actions">
              {onManageProfile ? <button className="secondary" type="button" onClick={onManageProfile}>Manage profile</button> : null}
              {onSignOut ? <button className="secondary" type="button" disabled={signingOut}
                onClick={() => void signOut()}>{signingOut ? "Signing out…" : "Sign out"}</button> : null}
            </div>
            {error ? <p role="alert">{error}</p> : null}
          </>
        ) : null}
      </div>
    </section>
  );
}
