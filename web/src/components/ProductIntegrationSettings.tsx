import { Plug } from "lucide-react";
import { useState } from "react";
import type { Product, ProductIntegration } from "../types/domain";

const options = [
  { id: "gmail_activity", label: "Gmail activity sync" },
  { id: "gmail_drafts", label: "Gmail drafts" },
  { id: "anthropic_drafts", label: "Anthropic demo drafts" },
  { id: "sms", label: "SMS delivery" },
] as const;

export function ProductIntegrationSettings({ product, save }: {
  product: Product;
  save: (productId: string, update: Partial<Product>) => Promise<void>;
}) {
  const [pending, setPending] = useState<{ id: ProductIntegration; enabled: boolean }>();
  const [error, setError] = useState("");
  const preferences = {
    gmail_activity: true, gmail_drafts: true, anthropic_drafts: true, sms: true,
    ...product.integration_preferences,
  };

  async function change(id: ProductIntegration, enabled: boolean) {
    setPending({ id, enabled });
    setError("");
    try {
      await save(product.id, { integration_preferences: { ...preferences, [id]: enabled } });
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not update product integrations.");
    } finally {
      setPending(undefined);
    }
  }

  return (
    <section className="product-profile-section">
      <header className="product-profile-section-heading">
        <Plug size={16} aria-hidden="true" />
        <div>
          <h2>Product integrations</h2>
          <p>Choose which connected tools this product can use.</p>
        </div>
      </header>
      <div className="product-profile-section-fields product-integration-options">
        {options.map(({ id, label }) => (
          <label key={id}><input type="checkbox" checked={pending?.id === id ? pending.enabled : preferences[id]} disabled={Boolean(pending)}
            onChange={(event) => void change(id, event.target.checked)} /> {label}</label>
        ))}
        {pending ? <small role="status">Saving…</small> : null}
        {error ? <small role="alert">{error}</small> : null}
      </div>
    </section>
  );
}
