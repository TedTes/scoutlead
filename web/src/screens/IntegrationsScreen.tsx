import {
  AlertTriangle,
  Check,
} from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { AnthropicConnectionSettings } from "../components/AnthropicConnectionSettings";
import { IntegrationRow } from "../components/IntegrationRow";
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
  const [gmailExpanded, setGmailExpanded] = useState(false);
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

  const gmailError = gmailConnectionStatus?.sync_error || gmailConnectionStatus?.last_error;
  const configurationError = isGmailConfigurationError(gmailError);
  const gmailPaused = Boolean(gmailConnectionStatus?.sync_paused);
  const reconnectGmail = gmailConnected && !configurationError && (
    !gmailSyncEnabled || /invalid_grant|invalid credentials|revoked|reauthoriz|reconnect/i.test(gmailError ?? "")
  );
  const syncNeedsAttention = Boolean(gmailError || reconnectGmail);
  const canConnectGmail = Boolean(gmailConnectionStatus) && !gmailConnected && !configurationError;
  const syncStatus = !gmailConnectionStatus ? "Loading"
    : syncNeedsAttention ? "Needs attention"
    : !gmailSyncEnabled ? "Off" : gmailPaused ? "Paused" : "Connected";
  const syncDescription = configurationError ? "Sync is blocked by a workspace configuration issue."
    : reconnectGmail ? "Reconnect Gmail to restore activity sync."
    : gmailError ? "Gmail activity sync needs attention."
    : gmailConnected ? gmailEmail
    : "Import matched sent emails, replies, and bounces.";
  const draftsError = gmailDrafts?.error;
  const draftsConfigurationError = isGmailConfigurationError(draftsError);
  const canConnectDrafts = gmailDrafts?.configured && (!gmailDrafts.connected || draftsError) && !draftsConfigurationError;
  const draftsStatus = !gmailConnectionStatus ? "Loading" : draftsError ? "Needs attention"
    : !gmailDrafts?.configured ? "Unavailable" : gmailDrafts.connected ? "Connected" : "Off";
  const draftsDescription = draftsConfigurationError ? "Saving drafts is blocked by a workspace configuration issue."
    : draftsError ? "Saving drafts needs attention."
    : gmailDrafts?.email_address || "Save outreach in Gmail for review and sending.";
  const gmailNeedsAttention = syncNeedsAttention || Boolean(draftsError);
  const gmailToolConnected = gmailConnected || Boolean(gmailDrafts?.connected);
  const gmailStatus = gmailNeedsAttention ? "Needs attention" : !gmailConnectionStatus ? "Loading"
    : gmailToolConnected ? "Connected" : "Off";

  return (
    <div className="integrations-page">
      <div className="integrations-wrap">
        <h2 className="integration-group-label">AI providers</h2>
        <AnthropicConnectionSettings api={territoryApi} />

        <h2 className="integration-group-label">Messaging</h2>
        <IntegrationRow
          logo="G"
          logoTone="gmail"
          title="Gmail"
          status={gmailStatus}
          statusTone={gmailNeedsAttention ? "warning" : gmailStatus === "Connected" ? "on" : "off"}
          description={gmailConnectionStatus?.email_address || gmailDrafts?.email_address || "Sync email activity and save outreach drafts."}
          expanded={gmailExpanded}
          onToggle={() => setGmailExpanded((current) => !current)}
          details={(
            <div className="gmail-tool-details">
              <section className="integration-detail-stack" aria-label="Activity sync">
                <div className="integration-name">
                  <h3>Activity sync</h3>
                  <span className={`integration-status ${syncNeedsAttention ? "warning" : syncStatus === "Connected" ? "on" : "off"}`}>{syncStatus}</span>
                </div>
                <p>{syncDescription}</p>
                {gmailSyncEnabled && !syncNeedsAttention ? (
                  <p>{gmailPaused ? "Sync is paused." : gmailConnectionStatus?.last_synced_at
                    ? `Last synced ${new Date(gmailConnectionStatus.last_synced_at).toLocaleString()}`
                    : "Waiting for the first sync."}</p>
                ) : null}
                {gmailError ? <TechnicalDetails message={gmailError} /> : null}
                <div className="integration-detail-actions">
                  {canConnectGmail || reconnectGmail ? (
                    <button aria-label="Connect Gmail activity sync" className="integration-button primary" type="button"
                      disabled={connectingGmail || disconnectingGmail}
                      onClick={() => void connectGmail()}>
                      {connectingGmail ? "Connecting…" : "Connect"}
                    </button>
                  ) : gmailSyncEnabled && !configurationError ? (
                    <>
                      {!gmailPaused ? (
                        <button className="integration-button primary" type="button" disabled={syncingGmail}
                          onClick={() => void syncGmail()}>Sync now</button>
                      ) : null}
                      <button className={gmailPaused ? "integration-button primary" : "integration-button"}
                        type="button" disabled={syncingGmail} onClick={() => void toggleGmailSync()}>
                        {gmailPaused ? "Resume sync" : "Pause sync"}
                      </button>
                    </>
                  ) : null}
                  {gmailConnectionStatus && !canConnectGmail ? <button type="button" className="integration-button" disabled={syncingGmail}
                    onClick={() => void refreshGmailConnection()}>Refresh status</button> : null}
                  {gmailConnected ? (
                    <button aria-label="Disconnect Gmail activity sync" className="integration-button" type="button"
                      disabled={connectingGmail || disconnectingGmail}
                      onClick={() => void disconnectAccountGmail()}>
                      {disconnectingGmail ? "Disconnecting…" : "Disconnect"}
                    </button>
                  ) : null}
                </div>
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

              <section className="integration-detail-stack" aria-label="Drafts">
                <div className="integration-name">
                  <h3>Drafts</h3>
                  <span className={`integration-status ${draftsError ? "warning" : draftsStatus === "Connected" ? "on" : "off"}`}>{draftsStatus}</span>
                </div>
                <p>{draftsDescription}</p>
                {draftsError ? <TechnicalDetails message={draftsError} /> : null}
                {canConnectDrafts || gmailDrafts?.connected ? <div className="integration-detail-actions">
                  {canConnectDrafts ? (
                    <button aria-label="Connect Gmail drafts" className="integration-button primary" type="button"
                      disabled={connectingGmail || disconnectingGmailDrafts} onClick={() => void connectGmail(true)}>
                      {connectingGmail ? "Connecting…" : "Connect"}
                    </button>
                  ) : null}
                  {gmailDrafts?.connected ? (
                    <button aria-label="Disconnect Gmail drafts" className="integration-button" type="button" disabled={connectingGmail || disconnectingGmailDrafts}
                      onClick={() => void disconnectDrafts()}>{disconnectingGmailDrafts ? "Disconnecting…" : "Disconnect"}</button>
                  ) : null}
                </div> : null}
              </section>

              <section className="integration-detail-stack" aria-label="Sender details">
                <div className="integration-name">
                  <h3>Sender details</h3>
                  <span className={`integration-status ${senderProfile?.complete ? "on" : "off"}`}>
                    {!senderLoaded ? "Loading" : senderProfile?.complete ? "Ready" : "Required"}
                  </span>
                </div>
                <p>Business details shown in outbound email footers.</p>
                {senderLoaded ? (
                  <div className="integration-sender-fields">
                    <label className="field">
                      <span>Business or legal name</span>
                      <input autoComplete="organization" value={senderLegalName}
                        onChange={(event) => setSenderLegalName(event.target.value)} />
                    </label>
                    <label className="field">
                      <span>Public contact</span>
                      <input placeholder="Email, phone, or website" value={senderContact}
                        onChange={(event) => setSenderContact(event.target.value)} />
                    </label>
                    <label className="field integration-sender-address">
                      <span>Physical mailing address</span>
                      <textarea autoComplete="street-address" rows={2} value={senderMailingAddress}
                        onChange={(event) => setSenderMailingAddress(event.target.value)} />
                    </label>
                  </div>
                ) : null}
                <div className="integration-sender-meta" aria-live="polite">
                  {senderSaveState === "saving" ? <span className="integration-autosave">Saving…</span> : null}
                  {senderSaveState === "saved" ? <span className="integration-autosave saved"><Check size={12} /> Saved</span> : null}
                  {senderSaveState === "error" ? <span className="integration-autosave error"><AlertTriangle size={12} /> Could not save</span> : null}
                </div>
              </section>
              <a className="integration-policy-link" href="/privacy.html">Privacy Policy</a>
            </div>
          )}
        />
      </div>
    </div>
  );
}

function isGmailConfigurationError(error?: string | null) {
  return /fernet|encryption[_ ]key/i.test(error ?? "");
}

function TechnicalDetails({ message }: { message: string }) {
  return (
    <details className="integration-technical-details">
      <summary>Technical details</summary>
      <p>{message}</p>
    </details>
  );
}
