import {
  AlertTriangle,
  Check,
  Link2,
  PlugZap,
  Save,
} from "lucide-react";
import { useEffect, useRef, useState } from "react";
import type { ReactNode } from "react";
import { useToast } from "../shared-ui";
import { useAppData } from "../state/app-data";
import type { SenderProfile } from "../types/domain";

export function IntegrationsScreen() {
  const {
    selectedProduct,
    selectedProductId,
    gmailConnectionStatus,
    refreshGmailConnection,
    disconnectGmail,
    updateProduct,
    territoryApi,
  } = useAppData();
  const { showToast } = useToast();
  const [connectingGmail, setConnectingGmail] = useState(false);
  const [syncingGmail, setSyncingGmail] = useState(false);
  const [disconnectingGmail, setDisconnectingGmail] = useState(false);
  const [webhookUrl, setWebhookUrl] = useState("");
  const [webhookEnabled, setWebhookEnabled] = useState(false);
  const [editingWebhook, setEditingWebhook] = useState(false);
  const [savingWebhook, setSavingWebhook] = useState(false);
  const [senderProfile, setSenderProfile] = useState<SenderProfile | null>(null);
  const [senderLoaded, setSenderLoaded] = useState(false);
  const [senderSaveState, setSenderSaveState] = useState<"idle" | "saving" | "saved" | "error">("idle");
  const [senderLegalName, setSenderLegalName] = useState("");
  const [senderMailingAddress, setSenderMailingAddress] = useState("");
  const [senderContact, setSenderContact] = useState("");
  const lastSavedSender = useRef("");
  const senderSaveVersion = useRef(0);

  const gmailConnected = Boolean(gmailConnectionStatus?.connected);
  const gmailEmail = gmailConnectionStatus?.email_address || "Connected account";
  const webhookActive = Boolean(selectedProduct?.webhook_enabled && selectedProduct.webhook_url);
  const webhookUrlValid = !webhookUrl.trim() || /^https?:\/\//i.test(webhookUrl.trim());

  useEffect(() => {
    setWebhookUrl(selectedProduct?.webhook_url || "");
    setWebhookEnabled(Boolean(selectedProduct?.webhook_enabled));
    setEditingWebhook(false);
  }, [selectedProduct?.id, selectedProduct?.webhook_enabled, selectedProduct?.webhook_url]);

  useEffect(() => {
    void territoryApi.getSenderProfile().then((profile) => {
      const values = {
        sender_legal_name: profile.sender_legal_name || "",
        sender_mailing_address: profile.sender_mailing_address || "",
        sender_contact: profile.sender_contact || "",
      };
      setSenderProfile(profile);
      setSenderLegalName(values.sender_legal_name);
      setSenderMailingAddress(values.sender_mailing_address);
      setSenderContact(values.sender_contact);
      lastSavedSender.current = JSON.stringify(values);
      setSenderLoaded(true);
    }).catch(() => {
      setSenderProfile(null);
      lastSavedSender.current = JSON.stringify({
        sender_legal_name: "",
        sender_mailing_address: "",
        sender_contact: "",
      });
      setSenderLoaded(true);
    });
  }, [territoryApi]);

  useEffect(() => {
    if (!senderLoaded) return;
    const values = {
      sender_legal_name: senderLegalName.trim(),
      sender_mailing_address: senderMailingAddress.trim(),
      sender_contact: senderContact.trim(),
    };
    const snapshot = JSON.stringify(values);
    if (snapshot === lastSavedSender.current) return;

    const version = senderSaveVersion.current + 1;
    senderSaveVersion.current = version;
    setSenderSaveState("saving");
    let savedIndicatorTimeout: number | undefined;
    const saveTimeout = window.setTimeout(() => {
      void territoryApi.updateSenderProfile({
        sender_legal_name: values.sender_legal_name || null,
        sender_mailing_address: values.sender_mailing_address || null,
        sender_contact: values.sender_contact || null,
      }).then((profile) => {
        if (senderSaveVersion.current !== version) return;
        lastSavedSender.current = snapshot;
        setSenderProfile(profile);
        setSenderSaveState("saved");
        savedIndicatorTimeout = window.setTimeout(() => {
          if (senderSaveVersion.current === version) setSenderSaveState("idle");
        }, 1800);
      }).catch((error) => {
        if (senderSaveVersion.current !== version) return;
        setSenderSaveState("error");
        showToast({
          title: "Sender details were not saved",
          message: error instanceof Error ? error.message : String(error),
          tone: "red",
        });
      });
    }, 650);

    return () => {
      window.clearTimeout(saveTimeout);
      if (savedIndicatorTimeout) window.clearTimeout(savedIndicatorTimeout);
    };
  }, [senderContact, senderLegalName, senderLoaded, senderMailingAddress, showToast, territoryApi]);

  useEffect(() => {
    const handleGmailMessage = (event: MessageEvent) => {
      if (event.data?.type === "scoutlead:gmail:connected" || event.data?.type === "scoutlead:gmail:failed") {
        void refreshGmailConnection(selectedProductId);
      }
    };
    window.addEventListener("message", handleGmailMessage);
    return () => window.removeEventListener("message", handleGmailMessage);
  }, [refreshGmailConnection, selectedProductId]);

  const connectGmail = async (sync = false) => {
    if (!selectedProduct || connectingGmail) return;
    setConnectingGmail(true);
    try {
      const response = await territoryApi.getGmailAuthorizationUrl(selectedProduct.id, sync);
      if (!response?.authorization_url) return;
      const popup = window.open(
        response.authorization_url,
        "scoutlead-gmail-connect",
        "popup,width=520,height=720",
      );
      if (!popup) window.location.href = response.authorization_url;
      window.setTimeout(() => void refreshGmailConnection(selectedProduct.id), 1200);
    } catch (error) {
      showToast({
        title: "Gmail connection failed",
        message: error instanceof Error ? error.message : String(error),
        tone: "red",
      });
    } finally {
      setConnectingGmail(false);
    }
  };

  const syncGmail = async (link?: { messageId: string; leadId: string }) => {
    if (!selectedProduct || syncingGmail) return;
    setSyncingGmail(true);
    try {
      if (link) {
        await territoryApi.linkGmailMessage(selectedProduct.id, link.messageId, link.leadId);
      } else {
        await territoryApi.syncGmail(selectedProduct.id);
      }
      await refreshGmailConnection(selectedProduct.id);
      showToast({ title: link ? "Message linked" : "Gmail sync queued", tone: "green" });
    } catch (error) {
      showToast({ title: "Gmail sync failed", message: error instanceof Error ? error.message : String(error), tone: "red" });
    } finally {
      setSyncingGmail(false);
    }
  };

  const toggleGmailSync = async () => {
    if (!selectedProduct || syncingGmail) return;
    setSyncingGmail(true);
    try {
      await territoryApi.setGmailSyncPaused(selectedProduct.id, !gmailConnectionStatus?.sync_paused);
      await refreshGmailConnection(selectedProduct.id);
    } catch (error) {
      showToast({ title: "Could not update Gmail sync", message: error instanceof Error ? error.message : String(error), tone: "red" });
    } finally {
      setSyncingGmail(false);
    }
  };

  const disconnectAccountGmail = async () => {
    if (!selectedProduct || disconnectingGmail) return;
    setDisconnectingGmail(true);
    try {
      await disconnectGmail(selectedProduct.id);
      showToast({ title: "Gmail disconnected", message: "This account will not send through Gmail.", tone: "green" });
    } catch (error) {
      showToast({
        title: "Gmail disconnect failed",
        message: error instanceof Error ? error.message : String(error),
        tone: "red",
      });
    } finally {
      setDisconnectingGmail(false);
    }
  };

  const saveWebhook = async () => {
    if (!selectedProduct || savingWebhook || !webhookUrlValid) return;
    setSavingWebhook(true);
    try {
      const nextUrl = webhookUrl.trim();
      await updateProduct(selectedProduct.id, {
        webhook_url: nextUrl || null,
        webhook_enabled: Boolean(nextUrl && webhookEnabled),
      });
      setEditingWebhook(false);
      showToast({ title: "Webhook saved", message: "Approved shortlist delivery settings were updated.", tone: "green" });
    } catch (error) {
      showToast({
        title: "Webhook was not saved",
        message: error instanceof Error ? error.message : String(error),
        tone: "red",
      });
    } finally {
      setSavingWebhook(false);
    }
  };

  const toggleWebhook = async () => {
    if (!selectedProduct || savingWebhook) return;
    if (!selectedProduct.webhook_url) {
      setEditingWebhook(true);
      setWebhookEnabled(true);
      return;
    }
    setSavingWebhook(true);
    try {
      await updateProduct(selectedProduct.id, {
        webhook_enabled: !webhookActive,
      });
      showToast({
        title: !webhookActive ? "Webhook enabled" : "Webhook disabled",
        tone: "green",
      });
    } catch (error) {
      showToast({
        title: "Webhook update failed",
        message: error instanceof Error ? error.message : String(error),
        tone: "red",
      });
    } finally {
      setSavingWebhook(false);
    }
  };

  if (!selectedProduct) {
    return (
      <div className="integrations-page">
        <section className="integrations-empty">
          <p>Create or select a product before connecting account and workflow tools.</p>
        </section>
      </div>
    );
  }

  return (
    <div className="integrations-page">
      <div className="integrations-wrap">
        <header className="integrations-header">
          <p>
            Connect where approved contacts and outreach go. Gmail connects once for this account and is available
            across products; product-specific workflow outputs stay below.
          </p>
        </header>

        <IntegrationGroup title="Email sender" />
        <section className="integration-sender-form">
          <header className="integration-sender-head">
            <div>
              <strong>Email sender details</strong>
              <p>Business information shown in outbound email footers.</p>
            </div>
            <div className="integration-sender-meta" aria-live="polite">
              {senderSaveState === "saving" ? <span className="integration-autosave">Saving...</span> : null}
              {senderSaveState === "saved" ? (
                <span className="integration-autosave saved"><Check size={12} /> Saved</span>
              ) : null}
              {senderSaveState === "error" ? (
                <span className="integration-autosave error"><AlertTriangle size={12} /> Not saved</span>
              ) : null}
              <span className={`integration-status ${senderProfile?.complete ? "on" : "off"}`}>
                {senderProfile?.complete ? "Ready" : "Required"}
              </span>
            </div>
          </header>
          <div className="integration-sender-fields">
            <label className="field">
              <span>Business or legal name</span>
              <input
                autoComplete="organization"
                placeholder="Example Studio Inc."
                value={senderLegalName}
                onChange={(event) => setSenderLegalName(event.target.value)}
              />
            </label>
            <label className="field">
              <span>Public contact</span>
              <input
                placeholder="Email, phone, or website"
                value={senderContact}
                onChange={(event) => setSenderContact(event.target.value)}
              />
            </label>
            <label className="field integration-sender-address">
              <span>Physical mailing address</span>
              <textarea
                autoComplete="street-address"
                placeholder="Street address, city, region, postal code, country"
                rows={2}
                value={senderMailingAddress}
                onChange={(event) => setSenderMailingAddress(event.target.value)}
              />
            </label>
          </div>
        </section>

        <IntegrationGroup title="Sending" />
        <IntegrationRow
          active={gmailConnected}
          logo="G"
          logoTone="gmail"
          title="Gmail"
          status={gmailConnected ? "Connected" : "Off"}
          statusTone={gmailConnected ? "on" : "off"}
          description={
            <>
              {gmailConnected ? (
                <>
                  <span className="integration-ok">
                    <Check size={12} /> Gmail connected
                  </span>{" "}
                  · {gmailEmail} can send approved outreach for any product.
                </>
              ) : (
                "Connect Gmail to send approved outreach from your inbox."
              )}{" "}
              <a href="/privacy.html">Privacy Policy</a>
            </>
          }
          action={
            gmailConnected ? (
              <button
                aria-label="Disconnect Gmail"
                className="integration-button"
                disabled={disconnectingGmail}
                type="button"
                onClick={() => void disconnectAccountGmail()}
              >
                {disconnectingGmail ? "Disconnecting..." : "Disconnect"}
              </button>
            ) : (
              <button
                className="integration-button primary"
                disabled={connectingGmail}
                type="button"
                onClick={() => void connectGmail()}
              >
                <PlugZap size={14} />
                {connectingGmail ? "Connecting..." : "Connect"}
              </button>
            )
          }
        />

        {gmailConnected ? (
          <section className="integration-sender-card gmail-sync-card" aria-label="Gmail activity sync">
            <header><strong>Gmail activity sync</strong>
              <div className="contacted-actions">
                {gmailConnectionStatus?.sync_enabled ? <>
                  <button type="button" className="integration-button" disabled={syncingGmail} onClick={() => void toggleGmailSync()}>
                    {gmailConnectionStatus.sync_paused ? "Resume sync" : "Pause sync"}
                  </button>
                  {!gmailConnectionStatus.sync_paused ? (
                    <button type="button" className="integration-button" disabled={syncingGmail} onClick={() => void syncGmail()}>Sync now</button>
                  ) : null}
                  <button type="button" className="integration-button" disabled={syncingGmail}
                    onClick={() => void refreshGmailConnection(selectedProductId)}>Refresh status</button>
                </> : (
                  <button type="button" className="integration-button" disabled={connectingGmail} onClick={() => void connectGmail(true)}>Enable sync</button>
                )}
              </div>
            </header>
            <p>{gmailConnectionStatus?.sync_paused ? "Sync paused." : gmailConnectionStatus?.last_synced_at
              ? `Last synced ${new Date(gmailConnectionStatus.last_synced_at).toLocaleString()}`
              : "With your permission, ScoutLead checks Gmail for outreach, replies, and bounces and saves matched message details in the lead timeline."}</p>
            {gmailConnectionStatus?.sync_error ? <p role="alert">{gmailConnectionStatus.sync_error}</p> : null}
            {gmailConnectionStatus?.unmatched_messages?.map((message) => (
              <div className="gmail-sync-match" key={message.id}>
                <span><strong>{message.subject || "Gmail message"}</strong><br />{message.sender}</span>
                <select aria-label={`Link ${message.subject || "message"} to a lead`} value="" disabled={syncingGmail}
                  onChange={(event) => void syncGmail({ messageId: message.id, leadId: event.target.value })}>
                  <option value="" disabled>Link to a lead</option>
                  {message.leads.map((lead) => <option key={lead.id} value={lead.id}>{lead.name}</option>)}
                </select>
              </div>
            ))}
          </section>
        ) : null}

        <IntegrationRow
          logo="R"
          logoTone="resend"
          title="Resend"
          status="Disabled"
          statusTone="off"
          description="Transactional sending from a verified domain - alternative to Gmail"
          action={
            <button className="integration-button" disabled type="button">
              Enable
            </button>
          }
        />

        <IntegrationGroup title="Workflow outputs" />
        <IntegrationRow
          logo="S"
          logoTone="sheets"
          title="Google Sheets"
          description={
            <>
              <span className="integration-warn">
                <AlertTriangle size={12} /> needs Google Sheets permission
              </span>{" "}
              - connect separately
            </>
          }
          action={
            <button className="integration-toggle" disabled type="button" aria-label="Google Sheets unavailable">
              <span />
            </button>
          }
        />

        <IntegrationRow
          active={webhookActive}
          logo="{}"
          logoTone="webhook"
          title="Webhook"
          description={
            webhookActive && selectedProduct.webhook_url
              ? selectedProduct.webhook_url
              : "POST approved contacts as JSON - Airtable, Notion, custom, Zapier"
          }
          action={
            <>
              {selectedProduct.webhook_url ? (
                <button className="integration-button" type="button" onClick={() => setEditingWebhook((open) => !open)}>
                  <Link2 size={14} />
                  Edit
                </button>
              ) : (
                <button className="integration-button" type="button" onClick={() => setEditingWebhook(true)}>
                  Configure
                </button>
              )}
              <button
                aria-label={webhookActive ? "Disable webhook" : "Enable webhook"}
                aria-pressed={webhookActive}
                className={webhookActive ? "integration-toggle on" : "integration-toggle"}
                disabled={savingWebhook}
                type="button"
                onClick={() => void toggleWebhook()}
              >
                <span />
              </button>
            </>
          }
        />
        {editingWebhook ? (
          <form
            className="integration-webhook-form"
            onSubmit={(event) => {
              event.preventDefault();
              void saveWebhook();
            }}
          >
            <label className="field">
              <span>Webhook URL</span>
              <input
                autoFocus
                placeholder="https://hooks.example/approved-shortlist"
                value={webhookUrl}
                onChange={(event) => setWebhookUrl(event.target.value)}
              />
              {!webhookUrlValid ? <em>Use a full http or https URL.</em> : null}
            </label>
            <label className="integration-check">
              <input
                checked={webhookEnabled}
                disabled={!webhookUrl.trim()}
                type="checkbox"
                onChange={(event) => setWebhookEnabled(event.target.checked)}
              />
              Enable webhook delivery
            </label>
            <button className="integration-button primary" disabled={!webhookUrlValid || savingWebhook} type="submit">
              <Save size={14} />
              {savingWebhook ? "Saving..." : "Save"}
            </button>
          </form>
        ) : null}

        <IntegrationRow
          logo="H"
          logoTone="hubspot"
          title="HubSpot"
          status="Later"
          statusTone="later"
          description="Create/update CRM contacts with fit verdict and evidence"
          action={
            <button className="integration-button" disabled type="button">
              Soon
            </button>
          }
        />
      </div>
    </div>
  );
}

function IntegrationGroup({ title }: { title: string }) {
  return <div className="integration-group-label">{title}</div>;
}

function IntegrationRow({
  active = false,
  action,
  description,
  logo,
  logoTone,
  status,
  statusTone = "off",
  title,
}: {
  active?: boolean;
  action: ReactNode;
  description: ReactNode;
  logo: string;
  logoTone: "gmail" | "hubspot" | "resend" | "sender" | "sheets" | "webhook";
  status?: string;
  statusTone?: "later" | "off" | "on";
  title: string;
}) {
  return (
    <section className={active ? "integration-row active" : "integration-row"}>
      <span className={`integration-logo ${logoTone}`}>{logo}</span>
      <div className="integration-main">
        <div className="integration-name">
          <strong>{title}</strong>
          {status ? <span className={`integration-status ${statusTone}`}>{status}</span> : null}
        </div>
        <p>{description}</p>
      </div>
      <div className="integration-actions">{action}</div>
    </section>
  );
}
