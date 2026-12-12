import { Sparkles } from "lucide-react";
import { useRef, useState } from "react";
import type { ApiClient } from "../api/client";
import { Modal } from "../shared-ui";
import type { ContactedDraftChannel, LeadOutcomeRecord } from "../types/domain";

export function ContactedDraftComposer({ api, leadId, channel, label, onClose, onLog, onSaved }: {
  api: ApiClient;
  leadId: string;
  channel: ContactedDraftChannel;
  label: string;
  onClose: () => void;
  onLog: () => void;
  onSaved: (draft: LeadOutcomeRecord) => void;
}) {
  const [subject, setSubject] = useState("");
  const [body, setBody] = useState("");
  const [instructions, setInstructions] = useState("");
  const [busy, setBusy] = useState<"generate" | "save">();
  const [error, setError] = useState("");
  const requestId = useRef(crypto.randomUUID());

  const generate = async () => {
    if (busy) return;
    setBusy("generate");
    setError("");
    try {
      const draft = await api.previewContactedDraft(leadId, {
        channel, instructions: instructions.trim() || undefined,
      });
      setSubject(draft.subject ?? "");
      setBody(draft.body);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not generate the draft.");
    } finally {
      setBusy(undefined);
    }
  };

  return (
    <Modal title={channel === "phone" ? "Draft a call script" : `Draft ${label.toLowerCase()}`}
      onClose={() => { if (!busy) onClose(); }}>
      <form className="contacted-form" onSubmit={async (event) => {
        event.preventDefault();
        if (busy || !body.trim()) return;
        setBusy("save");
        setError("");
        try {
          const draft = await api.saveContactedDraft(leadId, {
            channel, subject: channel === "email" ? subject.trim() || null : null,
            body: body.trim(), request_id: requestId.current,
          });
          onSaved(draft);
        } catch (cause) {
          setError(cause instanceof Error ? cause.message : "Could not save the draft.");
        } finally {
          setBusy(undefined);
        }
      }}>
        <label>Instructions <input type="text" maxLength={1500} value={instructions} disabled={Boolean(busy)}
          placeholder="Optional guidance for the draft" onChange={(event) => setInstructions(event.target.value)} /></label>
        <div className="contacted-actions">
          <button className="secondary" type="button" disabled={Boolean(busy)} onClick={() => void generate()}>
            <Sparkles size={14} /> {busy === "generate" ? "Generating…" : "Generate draft"}
          </button>
        </div>
        {channel === "email" ? (
          <label>Subject <input value={subject} disabled={Boolean(busy)} maxLength={500}
            onChange={(event) => setSubject(event.target.value)} /></label>
        ) : null}
        <label>{channel === "phone" ? "Call script" : "Message"} <textarea rows={7} value={body}
          disabled={Boolean(busy)} maxLength={20000} onChange={(event) => setBody(event.target.value)} /></label>
        {error ? <p role="alert">{error}</p> : null}
        <div className="dialog-actions">
          <button className="secondary" type="button" disabled={Boolean(busy)} onClick={onLog}>Log past outreach</button>
          <button className="secondary" type="button" disabled={Boolean(busy)} onClick={onClose}>Cancel</button>
          <button className="runbtn" type="submit" disabled={Boolean(busy) || !body.trim()}>
            {busy === "save" ? "Saving…" : "Save draft"}
          </button>
        </div>
      </form>
    </Modal>
  );
}
