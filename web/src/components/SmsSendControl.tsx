import { useEffect, useState } from "react";
import type { ApiClient } from "../api/client";
import { Modal } from "../shared-ui";
import type { SmsStatus } from "../types/domain";

export const smsStatusLabels: Record<SmsStatus, string> = {
  submitting: "SMS awaiting confirmation",
  unknown: "SMS status unconfirmed",
  queued: "SMS queued",
  sent: "SMS sent",
  delivered: "SMS delivered",
  failed: "SMS failed",
};

export function SmsSendControl({ api, leadId, recipient, draft, onSent }: {
  api: ApiClient;
  leadId: string;
  recipient?: string | null;
  draft?: string;
  onSent: (status: SmsStatus) => void;
}) {
  const [sender, setSender] = useState<string>();
  const [open, setOpen] = useState(false);
  useEffect(() => {
    let active = true;
    void api.getSmsAvailability().then((result) => {
      if (active) setSender(result.enabled ? result.sender || undefined : undefined);
    }).catch(() => { if (active) setSender(undefined); });
    return () => { active = false; };
  }, [api]);

  if (!sender) return null;
  return <>
    <button type="button" className="secondary" onClick={() => setOpen(true)}>Send SMS</button>
    {open ? <SmsSendDialog api={api} leadId={leadId} sender={sender} recipient={recipient}
      draft={draft} onClose={() => setOpen(false)} onSent={onSent} /> : null}
  </>;
}

function SmsSendDialog({ api, leadId, sender, recipient, draft, onClose, onSent }: {
  api: ApiClient; leadId: string; sender: string; recipient?: string | null; draft?: string;
  onClose: () => void; onSent: (status: SmsStatus) => void;
}) {
  const [requestId] = useState(() => crypto.randomUUID());
  const [to, setTo] = useState(recipient || "");
  const [body, setBody] = useState(draft || "");
  const [consent, setConsent] = useState(false);
  const [sending, setSending] = useState(false);
  const [attempted, setAttempted] = useState(false);
  const [error, setError] = useState("");

  return <Modal title="Send SMS" onClose={() => { if (!sending) onClose(); }}>
    <form className="contacted-form" onSubmit={async (event) => {
      event.preventDefault();
      if (sending || !consent || !to.trim() || !body.trim()) return;
      setSending(true);
      setAttempted(true);
      setError("");
      try {
        const result = await api.sendSms(leadId, {
          request_id: requestId, recipient: to, body, consent_confirmed: true,
        });
        onSent(result.status);
        onClose();
      } catch (cause) {
        setError(cause instanceof Error ? cause.message : "Could not confirm the SMS request.");
        setSending(false);
      }
    }}>
      <p>From {sender}</p>
      <label>To<input type="tel" value={to} onChange={(event) => setTo(event.target.value)} required readOnly={attempted} /></label>
      <label>Message<textarea value={body} onChange={(event) => setBody(event.target.value)} required
        maxLength={1600} rows={4} readOnly={attempted} /></label>
      <label className="sms-consent"><input type="checkbox" checked={consent} disabled={attempted}
        onChange={(event) => setConsent(event.target.checked)} />
        <span>The recipient has opted in to receive these texts.</span>
      </label>
      {error ? <p role="alert">{error}</p> : null}
      <div className="dialog-actions">
        <button type="button" className="secondary" disabled={sending} onClick={onClose}>Cancel</button>
        <button type="submit" className="runbtn" disabled={sending || !consent || !to.trim() || !body.trim()}>
          {sending ? "Submitting…" : attempted ? "Retry request" : "Send SMS"}
        </button>
      </div>
    </form>
  </Modal>;
}
