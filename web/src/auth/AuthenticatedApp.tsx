import { RedirectToSignIn, RedirectToSignUp, UserButton, useAuth, useClerk, useUser } from "@clerk/react";
import { useCallback, useLayoutEffect, useRef } from "react";
import { AdminApp } from "../admin/AdminApp";
import { App } from "../app/App";
import { BillingScreen } from "../billing/BillingScreen";
import { BILLING_PATH } from "../billing/plan";
import { getClerkPublishableKey, isAuthDisabled } from "../config/env";
import { AuthLoadingScreen } from "./AuthLoadingScreen";

export default function AuthenticatedApp() {
  const publishableKey = isAuthDisabled() ? "" : getClerkPublishableKey();
  const adminRoute = isAdminRoute();
  const billingRoute = window.location.pathname.replace(/\/$/, "") === BILLING_PATH;

  if (!publishableKey) {
    if (billingRoute) return <BillingScreen />;
    return adminRoute ? <AdminApp /> : <App />;
  }

  return <ClerkGate adminRoute={adminRoute} billingRoute={billingRoute} />;
}

function ClerkGate({ adminRoute, billingRoute }: { adminRoute: boolean; billingRoute: boolean }) {
  const { getToken, isLoaded, isSignedIn, orgId, userId } = useAuth();
  const { user } = useUser();
  const { openUserProfile, signOut } = useClerk();
  const getTokenRef = useRef(getToken);
  useLayoutEffect(() => {
    getTokenRef.current = getToken;
  }, [getToken]);
  const getAuthToken = useCallback(() => getTokenRef.current(), []);

  if (!isLoaded) {
    return <AuthLoadingScreen />;
  }

  if (!isSignedIn) {
    const destination = billingRoute ? BILLING_PATH : adminRoute ? "/admin" : "/app";
    const redirectProps = {
      fallbackRedirectUrl: destination,
      forceRedirectUrl: destination,
    };
    return preferredAuthMode() === "signup" ? (
      <RedirectToSignUp {...redirectProps} />
    ) : (
      <RedirectToSignIn {...redirectProps} />
    );
  }

  const approverLabel =
    user?.fullName || user?.primaryEmailAddress?.emailAddress || user?.username || undefined;
  const accountSlot = <UserButton appearance={{ elements: { avatarBox: "clerk-avatar-box" } }} />;

  if (billingRoute) {
    return <BillingScreen getAuthToken={getAuthToken} accountSlot={accountSlot} />;
  }

  if (adminRoute) {
    return (
      <AdminApp
        getAuthToken={getAuthToken}
        accountSlot={accountSlot}
        adminEmail={user?.primaryEmailAddress?.emailAddress || undefined}
      />
    );
  }

  return (
    <App
      key={`${userId}:${orgId ?? "personal"}`}
      getAuthToken={getAuthToken}
      accountId={user?.id}
      accountImageUrl={user?.imageUrl}
      accountEmail={user?.primaryEmailAddress?.emailAddress || undefined}
      accountName={user?.fullName || user?.username || undefined}
      approverLabel={approverLabel}
      onManageProfile={() => openUserProfile()}
      onSignOut={() => signOut({ redirectUrl: "/" })}
    />
  );
}

function isAdminRoute() {
  return typeof window !== "undefined" && (
    window.location.pathname === "/admin" || window.location.pathname.startsWith("/admin/")
  );
}

function preferredAuthMode() {
  if (typeof window === "undefined") return "signin";
  return new URLSearchParams(window.location.search).get("signup") === "1" ? "signup" : "signin";
}
