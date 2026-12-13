import {
  AlertTriangle,
  Check,
  PlugZap,
} from "lucide-react";
import { useEffect, useRef, useState } from "react";
import type { ReactNode } from "react";
import { AnthropicConnectionSettings } from "../components/AnthropicConnectionSettings";
import { useToast } from "../shared-ui";
import { useAppData } from "../state/app-data";
import type { SenderProfile } from "../types/domain";

export function IntegrationsScreen() {
  const {
    gmailConnectionStatus,
    refreshGmailConnection,
    territoryApi,
  } = useAppData();
  const { showToast } = useToast();
  const [connectingGmail, setConnectingGmail] = useState(false);
  const [syncingGmail, setSyncingGmail] = useState(false);
  const [disconnectingGmail, setDisconnectingGmail] = useState(false);
  const [disconnectingGmailDrafts, setDisconnectingGmailDrafts] = useState(false);
  const [sms, setSms] = useState<{ enabled: boolean; sender?: string | null }>();
  const [senderProfile, setSenderProfile] = useState<SenderProfile | null>(null);
  const [senderLoaded, setSenderLoaded] = useState(false);
  const [senderSaveState, setSenderSaveState] = useState<"idle" | "saving" | "saved" | "error">("idle");
  const [senderLegalName, setSenderLegalName] = useState("");
  const [senderMailingAddress, setSenderMailingAddress] = useState("");
  const [senderContact, setSenderContact] = useState("");
  const lastSavedSender = useRef("");
  const senderSaveVersion = useRef(0);

  const gmailConnected = Boolean(gmailConnectionStatus?.connected);
  const gmailSyncEnabled = Boolean(gmailConnectionStatus?.sync_enabled);
  const gmailEmail = gmailConnectionStatus?.email_address || "Connected account";
  const gmailDrafts = gmailConnectionStatus?.drafts;
  useEffect(() => {
    let active = true;
    void territoryApi.getSmsAvailability().then((value) => { if (active) setSms(value); }).catch(() => undefined);
    return () => { active = false; };
  }, [territoryApi]);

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
    const refresh = () => void refreshGmailConnection();
    const handleGmailMessage = (event: MessageEvent) => {
      if (event.data?.type === "scoutlead:gmail:connected" || event.data?.type === "scoutlead:gmail:failed") {
        refresh();
      }
    };
    window.addEventListener("message", handleGmailMessage);
    window.addEventListener("focus", refresh);
    return () => {
      window.removeEventListener("message", handleGmailMessage);
      window.removeEventListener("focus", refresh);
    };
  }, [refreshGmailConnection]);

  const connectGmail = async (drafts = false) => {
    if (connectingGmail) return;
    setConnectingGmail(true);
    try {
      const response = drafts ? await territoryApi.connectGmailDrafts()
        : await territoryApi.getGmailAuthorizationUrl();
      if (!response?.authorization_url) return;
      const popup = window.open(
        response.authorization_url,
        drafts ? "scoutlead-gmail-drafts-connect" : "scoutlead-gmail-connect",
        "popup,width=520,height=720",
      );
      if (!popup) window.location.href = response.authorization_url;
      window.setTimeout(() => void refreshGmailConnection(), 1200);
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

  const disconnectDrafts = async () => {
    if (disconnectingGmailDrafts) return;
    setDisconnectingGmailDrafts(true);
    try {
      await territoryApi.disconnectGmailDrafts();
      await refreshGmailConnection();
    } catch (error) {
      showToast({
        title: "Could not disconnect Gmail drafts",
        message: error instanceof Error ? error.message : String(error),
        tone: "red",
      });
    } finally {
      setDisconnectingGmailDrafts(false);
    }
  };

  const syncGmail = async (link?: { messageId: string; leadId: string }) => {
    if (syncingGmail) return;
    setSyncingGmail(true);
    try {
      if (link) {
        await territoryApi.linkGmailMessage(link.messageId, link.leadId);
      } else {
        await territoryApi.syncGmail();
      }
      await refreshGmailConnection();
      showToast({ title: link ? "Message linked" : "Gmail sync queued", tone: "green" });
    } catch (error) {
      showToast({ title: "Gmail sync failed", message: error instanceof Error ? error.message : String(error), tone: "red" });
    } finally {
      setSyncingGmail(false);
    }
  };

  const toggleGmailSync = async () => {
    if (syncingGmail) return;
    setSyncingGmail(true);
    try {
      await territoryApi.setGmailSyncPaused(!gmailConnectionStatus?.sync_paused);
      await refreshGmailConnection();
    } catch (error) {
      showToast({ title: "Could not update Gmail sync", message: error instanceof Error ? error.message : String(error), tone: "red" });
    } finally {
      setSyncingGmail(false);
    }
  };

  const disconnectAccountGmail = async () => {
    if (disconnectingGmail) return;
    setDisconnectingGmail(true);
    try {
      await territoryApi.disconnectGmail();
      await refreshGmailConnection();
      showToast({ title: "Gmail disconnected", message: "Gmail activity sync stopped.", tone: "green" });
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

  return (
    <div className="integrations-page">
      <div className="integrations-wrap">
        <header className="integrations-header">
          <p>
            Connect tools once, then choose which ones each product uses in Product settings.
          </p>
        </header>

        <IntegrationGroup title="API keys" />
        <AnthropicConnectionSettings api={territoryApi} />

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

        <IntegrationGroup title="Email" />
        <IntegrationRow
          active={gmailSyncEnabled}
          logo="G"
          logoTone="gmail"
          title="Gmail activity sync"
          status={gmailSyncEnabled ? "Connected" : gmailConnected ? "Reconnect for sync" : "Off"}
          statusTone={gmailSyncEnabled ? "on" : "off"}
          description={
            <>
              {gmailSyncEnabled ? <span className="integration-ok"><Check size={12} /> {gmailEmail}</span> : (
                "Grant read-only access so ScoutLead can save matched sent emails, replies, and bounces in your lead timeline."
              )}{" "}
              <a href="/privacy.html">Privacy Policy</a>
            </>
          }
          action={
            <>
              {!gmailSyncEnabled || gmailConnectionStatus?.sync_error ? (
                <button className="integration-button primary" disabled={connectingGmail || disconnectingGmail}
                  type="button" onClick={() => void connectGmail()}>
                  <PlugZap size={14} />
                  {connectingGmail ? "Connecting…" : gmailConnected ? "Reconnect" : "Connect"}
                </button>
              ) : null}
              {gmailConnected ? (
                <button aria-label="Disconnect Gmail" className="integration-button"
                  disabled={disconnectingGmail || connectingGmail} type="button"
                  onClick={() => void disconnectAccountGmail()}>
                  {disconnectingGmail ? "Disconnecting…" : "Disconnect"}
                </button>
              ) : null}
            </>
          }
        />

        {gmailSyncEnabled ? (
          <section className="integration-sender-card gmail-sync-card" aria-label="Gmail sync status">
            <header><strong>Sync status</strong>
              <div className="contacted-actions">
                <button type="button" className="integration-button" disabled={syncingGmail} onClick={() => void toggleGmailSync()}>
                  {gmailConnectionStatus?.sync_paused ? "Resume sync" : "Pause sync"}
                </button>
                {!gmailConnectionStatus?.sync_paused ? (
                  <button type="button" className="integration-button" disabled={syncingGmail} onClick={() => void syncGmail()}>Sync now</button>
                ) : null}
                <button type="button" className="integration-button" disabled={syncingGmail}
                  onClick={() => void refreshGmailConnection()}>Refresh status</button>
              </div>
            </header>
            <p>{gmailConnectionStatus?.sync_paused ? "Sync paused." : gmailConnectionStatus?.last_synced_at
              ? `Last synced ${new Date(gmailConnectionStatus.last_synced_at).toLocaleString()}`
              : "Waiting for the first sync."}</p>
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
          active={Boolean(gmailDrafts?.connected && gmailDrafts.configured && !gmailDrafts.error)}
          logo="G"
          logoTone="gmail"
          title="Gmail drafts"
          status={!gmailDrafts?.configured ? "Unavailable" : gmailDrafts.error ? "Reconnect" : gmailDrafts.connected ? "Connected" : "Off"}
          statusTone={gmailDrafts?.connected && gmailDrafts.configured && !gmailDrafts.error ? "on" : "off"}
          description={gmailDrafts?.error || (gmailDrafts?.connected
            ? `Save to Gmail Drafts in ${gmailDrafts.email_address}. Review and send in Gmail.`
            : "Save generated outreach in Gmail Drafts for manual review and sending.")}
          action={<>
            {gmailDrafts?.configured && (!gmailDrafts.connected || gmailDrafts.error) ? (
              <button className="integration-button primary" type="button"
                disabled={connectingGmail || disconnectingGmailDrafts} onClick={() => void connectGmail(true)}>
                <PlugZap size={14} />{gmailDrafts.connected ? "Reconnect" : "Connect"}
              </button>
            ) : null}
            {gmailDrafts?.connected ? (
              <button className="integration-button" type="button" disabled={connectingGmail || disconnectingGmailDrafts}
                onClick={() => void disconnectDrafts()}>Disconnect</button>
            ) : null}
          </>}
        />

        <IntegrationGroup title="Messaging" />
        <IntegrationRow active={Boolean(sms?.enabled)} logo="SMS" logoTone="sender" title="SMS"
          status={sms?.enabled ? "Available" : "Unavailable"}
          statusTone={sms?.enabled ? "on" : "off"}
          description={sms?.enabled && sms.sender ? `Workspace number ${sms.sender}` : "SMS delivery is configured for the workspace by an administrator."} />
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
  action?: ReactNode;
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
      {action ? <div className="integration-actions">{action}</div> : null}
    </section>
  );
}
