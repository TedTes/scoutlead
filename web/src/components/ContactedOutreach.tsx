import { useEffect, useRef, useState } from "react";
import { CalendarClock, ExternalLink, Plus } from "lucide-react";
import type { ApiClient } from "../api/client";
import type {
  DiscoveryResult, FollowUpInput, GeneratedOutreach, LeadDemo, LeadOutcomeChannel, LeadOutcomeValue,
  OutreachStage, OutreachStatus, TouchDetails, TouchInput,
} from "../types/domain";
import { Modal } from "../shared-ui";

const zone = "America/Toronto";
const day = new Intl.DateTimeFormat("en-CA", { timeZone: zone, year: "numeric", month: "2-digit", day: "2-digit" });
const readableDay = new Intl.DateTimeFormat("en-CA", { timeZone: zone, month: "short", day: "numeric", year: "numeric" });
export const outreachStages: Record<OutreachStage, string> = {
  awaiting_reply: "Awaiting reply", replied: "Replied", call_booked: "Call booked",
  won: "Won", lost: "Lost", no_reply: "No reply",
  not_reached: "Not reached yet", details_missing: "Outreach details missing",
};
// Derived by the API from the logged touches; they can be filtered on but not chosen.
const derivedStages = new Set<OutreachStage>(["not_reached", "details_missing"]);
const replyStages = new Set<OutreachStage>(["awaiting_reply", "no_reply"]);
export const selectableStages = (Object.keys(outreachStages) as OutreachStage[]).filter((stage) => !derivedStages.has(stage));
const channelLabels: Record<LeadOutcomeChannel, string> = {
  email: "Email", phone: "Call", text: "Text", instagram: "Instagram",
  visit: "Visit", contact_form: "Contact form", other: "Other",
};
const touchResults = {
  message_sent: "Message sent", reached: "Reached", voicemail: "Left voicemail", no_answer: "No answer",
};
const lostReasons = [
  ["not_a_fit", "Mismatch / not interested"], ["replied_negative", "Declined"],
  ["business_closed", "Business closed"], ["unsubscribed", "Opted out"],
  ["wrong_contact", "Wrong contact"], ["bounced", "Email bounced"],
  ["lost", "Has a web person"], ["lost", "Price"], ["lost", "Other"],
] as const;
const eventLabels: Partial<Record<LeadOutcomeValue, string>> = {
  ...touchResults,
  contacted: "Contacted", no_response: "No reply", replied: "Reply received",
  replied_positive: "Positive reply", replied_negative: "Declined", bounced: "Email bounced",
  wrong_contact: "Wrong contact", meeting_booked: "Call booked", won: "Won", lost: "Lost",
  not_a_fit: "Mismatch", business_closed: "Business closed", unsubscribed: "Opted out", auto_reply: "Automatic reply",
};

const asUtc = (value: string) => new Date(/(?:Z|[+-]\d\d:\d\d)$/.test(value) ? value : `${value}Z`);
export const contactDate = (value: string) => readableDay.format(asUtc(value));

function publicLink(value?: string) {
  try {
    const url = new URL(value || "");
    return url.protocol === "https:" || url.protocol === "http:" ? url.href : undefined;
  } catch {
    return undefined;
  }
}

function dueLabel(value: string) {
  const dueDay = day.format(asUtc(value));
  const today = day.format(new Date());
  const remaining = Math.round((Date.parse(dueDay) - Date.parse(today)) / 86_400_000);
  if (remaining === 0) return "Due today";
  if (remaining < 0) return `Overdue · ${contactDate(value)}`;
  return `${contactDate(value)} · in ${remaining} day${remaining === 1 ? "" : "s"}`;
}

export function OutreachTouchForm({ mode, onSave, onClose, prefill, demoLink }: {
  mode: "mark" | "log" | "backfill";
  onSave: (input: TouchInput) => Promise<void>;
  onClose: () => void;
  prefill?: Partial<TouchDetails> & { channel?: LeadOutcomeChannel };
  demoLink?: (channel: "email" | "text" | "instagram") => Promise<string>;
}) {
  const [channel, setChannel] = useState<LeadOutcomeChannel>(prefill?.channel || "email");
  const [outcome, setOutcome] = useState<LeadOutcomeValue>(mode === "log" && !prefill?.body ? "no_answer" : "message_sent");
  const [date, setDate] = useState(day.format(new Date()));
  const [input, setInput] = useState<TouchDetails>(prefill || {});
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const key = useRef(`manual:${crypto.randomUUID()}`);
  const fields = [
    ["sender", "From"], ["recipient", "To"], ["subject", "Subject or first line"], ["demo_url", "Demo link"],
  ] as const;

  return (
    <Modal title={mode === "mark" ? "Mark contacted" : mode === "backfill" ? "Log past outreach" : "Log touch"}
      onClose={() => { if (!busy) onClose(); }}>
      <form className="contacted-form" onSubmit={async (event) => {
        event.preventDefault();
        if (busy) return;
        setBusy(true);
        setError("");
        try {
          const now = new Date();
          const today = day.format(now);
          await onSave({
            outcome, channel, occurred_at: date === today ? now.toISOString() : `${date}T16:00:00Z`, note: note.trim() || undefined,
            details: { sender: input.sender, recipient: input.recipient, subject: input.subject, body: input.body, demo_url: input.demo_url },
            mark_contacted: mode === "mark", backfill: mode === "backfill" || date < today,
            event_key: key.current,
          });
          onClose();
        } catch (cause) {
          setError(cause instanceof Error ? cause.message : "Could not save outreach.");
        } finally {
          setBusy(false);
        }
      }}>
        <div className="contacted-form-row">
          <label>Channel<select value={channel} onChange={(event) => setChannel(event.target.value as LeadOutcomeChannel)}>
            {Object.entries(channelLabels).filter(([key]) => key !== "other").map(([key, label]) => <option key={key} value={key}>{label}</option>)}
          </select></label>
          <label>Date<input type="date" required max={day.format(new Date())} value={date} onChange={(event) => setDate(event.target.value)} /></label>
          <label>Result<select value={outcome} onChange={(event) => setOutcome(event.target.value as LeadOutcomeValue)}>
            {Object.entries(touchResults).filter(([key]) => mode === "log" || key !== "no_answer").map(([key, label]) => <option key={key} value={key}>{label}</option>)}
          </select></label>
        </div>
        <details open={Boolean(prefill?.subject || prefill?.body) || undefined}>
          <summary>Message details</summary>
          {fields.map(([field, label]) => (
            <label key={field}>{label}<input type={field === "demo_url" ? "url" : "text"} value={input[field] || ""}
              onChange={(event) => setInput({ ...input, [field]: event.target.value })} /></label>
          ))}
          {demoLink && (channel === "email" || channel === "text" || channel === "instagram") && !input.demo_url ? (
            <button type="button" className="secondary" disabled={busy} onClick={async () => {
              setBusy(true);
              try {
                const url = await demoLink(channel);
                setInput((current) => ({ ...current, demo_url: url }));
              } catch (cause) {
                setError(cause instanceof Error ? cause.message : "Could not create the link.");
              } finally {
                setBusy(false);
              }
            }}>Create tracked demo link</button>
          ) : null}
          <label>Message<textarea rows={3} value={input.body || ""} onChange={(event) => setInput({ ...input, body: event.target.value })} /></label>
        </details>
        <label>Notes<textarea rows={2} maxLength={2000} value={note} onChange={(event) => setNote(event.target.value)} /></label>
        {error ? <p role="alert">{error}</p> : null}
        <div className="dialog-actions">
          <button type="button" className="secondary" onClick={onClose} disabled={busy}>Cancel</button>
          <button type="submit" className="runbtn" disabled={busy}>{busy ? "Saving…" : "Save"}</button>
        </div>
      </form>
    </Modal>
  );
}

export function ContactedOutreach({ api, lead, activityOnly = false, onChanged, demo, drafts }: {
  api: ApiClient;
  lead: DiscoveryResult;
  activityOnly?: boolean;
  onChanged?: () => Promise<void>;
  demo?: LeadDemo | null;
  drafts?: GeneratedOutreach["channels"];
}) {
  const leadId = lead.outreach_lead_id || lead.id;
  const [data, setData] = useState<OutreachStatus | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [logMode, setLogMode] = useState<"log" | "backfill" | null>(null);
  const [prefill, setPrefill] = useState<(TouchDetails & { channel: LeadOutcomeChannel }) | undefined>();
  const [reminderMode, setReminderMode] = useState<"schedule" | "snooze" | null>(null);
  const [dueDate, setDueDate] = useState("");
  const [channel, setChannel] = useState<LeadOutcomeChannel>("email");
  const [lostOpen, setLostOpen] = useState(false);
  const [lostReason, setLostReason] = useState(0);
  const [lostNote, setLostNote] = useState("");
  useEffect(() => {
    let alive = true;
    setData(null);
    setError("");
    void api.getOutreachStatus(leadId).then((next) => { if (alive) setData(next); })
      .catch((cause) => { if (alive) setError(cause instanceof Error ? cause.message : "Unable to load outreach."); });
    return () => { alive = false; };
  }, [api, leadId]);

  const update = async (send: () => Promise<OutreachStatus | void>) => {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      setData(await send() || await api.getOutreachStatus(leadId));
      await onChanged?.();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not update outreach.");
    } finally {
      setBusy(false);
    }
  };

  const stage = data?.stage || lead.outreach_stage || "awaiting_reply";
  const reminder = data?.reminder;
  const closed = stage === "won" || stage === "lost" || (lead.contact_policy_status && lead.contact_policy_status !== "allowed");
  const timeline = data?.timeline || [];
  const hasOutreach = timeline.some((event) => ["contacted", "message_sent", "reached", "voicemail"].includes(event.outcome) && event.channel !== "other");
  const nextChannel = reminder?.channel;
  const followUpSubject = nextChannel === "email" ? drafts?.email?.follow_up_subject : undefined;
  const followUpBody = nextChannel === "email" ? drafts?.email?.follow_up_body
    : nextChannel === "text" ? drafts?.sms?.follow_up
    : nextChannel === "instagram" ? drafts?.instagram?.follow_up : undefined;

  const saveTouch = async (input: TouchInput) => {
    await api.recordOutreachTouch(leadId, input);
    setData(await api.getOutreachStatus(leadId));
    await onChanged?.();
  };
  const changeReminder = (input: FollowUpInput) => update(() => api.changeFollowUp(leadId, input));
  const openReminder = (mode: "schedule" | "snooze") => {
    setChannel(reminder?.channel || data?.suggestion?.channel || (lead.contact_email ? "email" : "phone"));
    setDueDate(mode === "snooze" && reminder ? day.format(asUtc(reminder.due_at)) : data?.suggestion?.date || day.format(new Date()));
    setReminderMode(mode);
  };

  if (!data && !error) return <div className="loading-indicator" role="status">Loading outreach…</div>;
  return (
    <div className="outreach-history-canvas contacted-workflow">
      {!activityOnly ? <>
        <div className="contacted-status-line">
          <label>Status<select aria-label="Outreach status" value={stage} disabled={busy || !data} onChange={(event) => {
            const value = event.target.value as OutreachStage;
            if (value === "lost") { setLostOpen(true); return; }
            const outcome: Partial<Record<OutreachStage, LeadOutcomeValue>> = {
              awaiting_reply: "awaiting_reply", replied: "replied", call_booked: "meeting_booked", won: "won", no_reply: "no_response",
            };
            if (outcome[value]) void update(async () => { await api.recordOutreachTouch(leadId, { outcome: outcome[value]!, channel: "other" }); });
          }}>{derivedStages.has(stage) ? <option value={stage} disabled>{outreachStages[stage]}</option> : null}
          {selectableStages.map((key) => (
            <option key={key} value={key} disabled={!hasOutreach && replyStages.has(key)}
              title={!hasOutreach && replyStages.has(key) ? "Log a sent message, voicemail or conversation first" : undefined}>
              {outreachStages[key]}
            </option>
          ))}</select></label>
          {lead.contact_email && lead.verification_status !== "invalid"
            ? <a href={`mailto:${lead.contact_email}`}>{lead.contact_email}</a>
            : <small>{lead.contact_email ? "Email marked invalid" : "Email unavailable"}</small>}
          {lead.contact_phone ? <a href={`tel:${lead.contact_phone}`}>{lead.contact_phone}</a> : null}
        </div>
        {(reminder || !closed) && data ? (
          <section className="contacted-next" aria-label="Next follow-up">
            <div><CalendarClock size={16} /><strong>Next follow-up</strong>
              <span>{reminder ? `${channelLabels[reminder.channel]} · ${dueLabel(reminder.due_at)}` : "Choose a reminder"}</span></div>
            <div className="contacted-actions">
              {reminder ? (
                <>
                  <button type="button" className="secondary" disabled={busy} onClick={() => void changeReminder({ action: "done", reminder_id: reminder.id })}>Done</button>
                  <button type="button" className="secondary" disabled={busy} onClick={() => openReminder("snooze")}>Snooze</button>
                  <button type="button" className="secondary" disabled={busy} onClick={() => void changeReminder({ action: "skip", reminder_id: reminder.id })}>Skip</button>
                </>
              ) : <button type="button" className="secondary" disabled={busy} onClick={() => openReminder("schedule")}>Schedule</button>}
            </div>
          </section>
        ) : null}
        {reminder && followUpBody ? (
          <details className="outreach-contact-log contacted-follow-up-draft">
            <summary>Follow-up draft</summary>
            {followUpSubject ? <strong>{followUpSubject}</strong> : null}
            <p className="contacted-message">{followUpBody}</p>
            <div className="contacted-actions">
              <button type="button" className="secondary" onClick={() => void navigator.clipboard
                .writeText([followUpSubject, followUpBody].filter(Boolean).join("\n\n"))
                .catch(() => setError("Could not copy the follow-up draft."))}>Copy</button>
              <button type="button" className="secondary" onClick={() => {
                setPrefill({ channel: reminder.channel, subject: followUpSubject, body: followUpBody,
                  recipient: (reminder.channel === "email" ? lead.contact_email : lead.contact_phone) || undefined });
                setLogMode("log");
              }}>Log follow-up</button>
            </div>
          </details>
        ) : null}
      </> : null}
      {error ? <p role="alert">{error}</p> : null}
      <section className="outreach-contact-log">
        <header><strong>{activityOnly ? "Activity" : "Timeline"}</strong>
          <div className="contacted-actions">
            {data && !hasOutreach ? <button type="button" onClick={() => setLogMode("backfill")}>Log past outreach</button> : null}
            <button type="button" onClick={() => setLogMode("log")}><Plus size={14} />Log touch</button>
          </div>
        </header>
        {data && !hasOutreach ? <p className="contacted-empty">Outreach details missing.</p> : null}
        <ol className="outreach-contact-timeline">
          {timeline.map((event) => {
            const details = event.details;
            const original = event.outcome === "demo_visit" && details?.touch_token
              ? timeline.find((item) => item.outcome !== "demo_visit" && item.details?.touch_token === details.touch_token)
              : undefined;
            const label = event.outcome === "demo_visit"
              ? details?.visit_class === "likely_automated" ? "Demo visit · likely automated" : "Demo visited"
              : event.outcome === "reminder" ? `Follow-up · ${details?.reminder_action || "scheduled"}`
              : eventLabels[event.outcome] || outreachStages.awaiting_reply;
            const link = publicLink(details?.demo_url);
            return <li key={event.id}>
              <span className="outreach-contact-dot" />
              <div><strong>{label}</strong>
                <span>{[contactDate(event.occurred_at), event.channel === "other" ? null : channelLabels[event.channel],
                  [details?.sender, details?.recipient].filter(Boolean).join(" → ")].filter(Boolean).join(" · ")}</span>
                {details?.subject ? <p>{details.subject}</p> : null}
                {event.note ? <p>{event.note}</p> : null}
                {details?.reason ? <p>{details.reason}</p> : null}
                {event.follow_up_at ? <em>Due {contactDate(event.follow_up_at)}</em> : null}
                {event.outcome === "demo_visit" ? (
                  <span>{original ? `From outreach on ${contactDate(original.occurred_at)}` : "No exact outreach match"}
                    {details?.duration_seconds ? ` · ${details.duration_seconds}s` : ""}</span>
                ) : null}
                {link ? <a href={link} target="_blank" rel="noreferrer"><ExternalLink size={12} /> Demo link</a> : null}
                {details?.body ? <details><summary>View message</summary><p className="contacted-message">{details.body}</p></details> : null}
              </div>
            </li>;
          })}
        </ol>
      </section>
      {logMode ? <OutreachTouchForm mode={logMode} onSave={saveTouch}
        prefill={prefill}
        demoLink={demo?.tracking_available && demo.approved_at
          ? async (channel) => (await api.createDemoTrackingLink(leadId, channel)).url : undefined}
        onClose={() => { setLogMode(null); setPrefill(undefined); }} /> : null}
      {reminderMode ? (
        <Modal title={reminderMode === "snooze" ? "Snooze follow-up" : "Schedule follow-up"} onClose={() => setReminderMode(null)}>
          <form className="contacted-form" onSubmit={(event) => {
            event.preventDefault();
            void changeReminder({ action: reminderMode, date: dueDate, channel, reminder_id: reminder?.id });
            setReminderMode(null);
          }}>
            <label>Date<input type="date" required value={dueDate} min={day.format(new Date())} onChange={(event) => setDueDate(event.target.value)} /></label>
            {reminderMode === "schedule" ? <label>Channel<select value={channel} onChange={(event) => setChannel(event.target.value as LeadOutcomeChannel)}>
              {Object.entries(channelLabels).filter(([key]) => key !== "other").map(([key, value]) => <option key={key} value={key}>{value}</option>)}
            </select></label> : null}
            <div className="dialog-actions"><button className="runbtn" type="submit">Save</button></div>
          </form>
        </Modal>
      ) : null}
      {lostOpen ? (
        <Modal title="Record lost outcome" onClose={() => setLostOpen(false)}>
          <form className="contacted-form" onSubmit={(event) => {
            event.preventDefault();
            const [outcome, reason] = lostReasons[lostReason];
            void update(async () => {
              await api.recordOutreachTouch(leadId, {
                outcome, channel: outcome === "bounced" ? "email" : "other", note: lostNote,
                details: { reason }, close_lead: true,
              });
            });
            setLostOpen(false);
          }}>
            <label>Reason<select value={lostReason} onChange={(event) => setLostReason(Number(event.target.value))}>
              {lostReasons.map(([, label], index) => <option key={label} value={index}>{label}</option>)}
            </select></label>
            <label>Note<textarea value={lostNote} required={lostReasons[lostReason][1] === "Other"} onChange={(event) => setLostNote(event.target.value)} /></label>
            <div className="dialog-actions"><button className="runbtn" type="submit">Save</button></div>
          </form>
        </Modal>
      ) : null}
    </div>
  );
}
