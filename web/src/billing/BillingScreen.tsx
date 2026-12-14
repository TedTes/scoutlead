import { ArrowLeft, ArrowUpRight } from "lucide-react";
import { useEffect, useMemo, useState, type ReactNode } from "react";
import { ApiClient } from "../api/client";
import { getApiBaseUrl } from "../config/env";
import type { BillingStatus } from "../types/domain";
import { BILLING_PRICE } from "./plan";

const SUBSCRIPTION_LABELS: Record<string, string> = {
  active: "Subscription active",
  trialing: "Trial active",
  incomplete: "Payment pending",
  past_due: "Payment past due",
  unpaid: "Payment required",
  paused: "Subscription paused",
};

export function BillingScreen({ getAuthToken, accountSlot }: {
  getAuthToken?: () => Promise<string | null>;
  accountSlot?: ReactNode;
}) {
  const api = useMemo(() => getAuthToken ? new ApiClient({
    baseUrl: getApiBaseUrl(), getToken: getAuthToken,
  }) : null, [getAuthToken]);
  return (
    <main className="billing-page">
      <header className="billing-header">
        <a href="/app"><ArrowLeft size={16} aria-hidden="true" /> Back to workspace</a>
        {accountSlot}
      </header>
      <section className="billing-panel" aria-labelledby="billing-title">
        <h1 id="billing-title">Billing</h1>
        <BillingPlan api={api} />
      </section>
    </main>
  );
}

export function BillingPlan({ api, compact = false }: { api: ApiClient | null; compact?: boolean }) {
  const [billing, setBilling] = useState<BillingStatus | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(Boolean(api));
  const [refreshCount, setRefreshCount] = useState(0);
  const [opening, setOpening] = useState(false);
  const checkout = new URLSearchParams(window.location.search).get("checkout");

  useEffect(() => {
    if (!api) return;
    let canceled = false;
    void api.getBilling().then((result) => {
      if (!canceled) setBilling(result);
    }).catch((failure: unknown) => {
      if (!canceled) setError(failure instanceof Error ? failure.message : "Could not load billing.");
    }).finally(() => {
      if (!canceled) setLoading(false);
    });
    return () => { canceled = true; };
  }, [api, refreshCount]);

  function refresh() {
    setError("");
    setLoading(true);
    setRefreshCount((current) => current + 1);
  }

  async function openStripe() {
    if (!api || !billing?.configured || loading || opening) return;
    setOpening(true);
    setError("");
    try {
      const result = billing.subscription_status
        ? await api.createBillingPortal() : await api.createBillingCheckout();
      window.location.assign(result.url);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Could not open Stripe billing.");
      setOpening(false);
    }
  }

  const status = billing?.subscription_status;
  const confirming = billing?.configured && checkout === "success" && !status;

  return (
        <div className={compact ? "settings-plan" : "landing-pricing-card"}>
          {compact ? (
            <div className="settings-plan-heading"><h2>Plan</h2><span>Early access · {BILLING_PRICE}/month</span></div>
          ) : (
            <><h2>Early access</h2><p className="billing-price"><strong>{BILLING_PRICE}</strong> <span>/ month</span></p></>
          )}
          {billing?.test_mode && <p className="billing-copy">Stripe test mode. No real charge.</p>}
          {!api && <p className="billing-copy">Subscriptions require a signed-in account.</p>}
          {loading && <p className="billing-copy" role="status">Loading billing…</p>}
          {billing && !billing.configured && <p className="billing-copy">Subscriptions are currently unavailable.</p>}
          {status && <p role="status">{SUBSCRIPTION_LABELS[status] ?? "Subscription on file"}</p>}
          {billing?.cancel_at_period_end && <p className="billing-copy">Cancels at the end of this billing period.</p>}
          {confirming && <p className="billing-copy" role="status">Waiting for Stripe to confirm your subscription.</p>}
          {billing?.configured && checkout === "canceled" && !status && <p className="billing-copy">Checkout canceled.</p>}
          {error && <p className="billing-copy" role="alert">{error}</p>}
          <div className="billing-actions">
            {billing?.configured && !confirming && (
              <button className="landing-nav-button landing-nav-primary" onClick={() => void openStripe()} disabled={loading || opening}>
                {opening ? "Opening Stripe…" : status ? "Manage subscription" : "Continue to Stripe"}
                <ArrowUpRight size={15} aria-hidden="true" />
              </button>
            )}
            {(confirming || error) && <button className="landing-nav-button" onClick={refresh} disabled={loading || opening}>Refresh billing</button>}
          </div>
          {billing?.configured && !status && !confirming && <p className="billing-copy">Renews monthly. Cancel anytime in Billing.</p>}
          <nav className="legal-links" aria-label="Legal">
            <a href="/terms.html">Terms of Service</a>
            <a href="/privacy.html">Privacy Policy</a>
          </nav>
        </div>
  );
}
