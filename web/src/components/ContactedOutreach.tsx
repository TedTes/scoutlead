import { useEffect, useId, useRef, useState } from "react";
import type { ReactNode } from "react";
import { CalendarClock, Ellipsis, ExternalLink, Plus } from "lucide-react";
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
const channelOrder = ["email", "text", "instagram", "phone", "contact_form", "visit"] as const;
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

const plural = (count: number, word: string) => `${count} ${word}${count === 1 ? "" : "s"}`;

/** Follow-up timing in workspace days, e.g. "16 days overdue" or "Due Dec 8 · in 3 days". */
export function followUpDue(value: string): { text: string; overdue: boolean } {
  const remaining = Math.round((Date.parse(day.format(asUtc(value))) - Date.parse(day.format(new Date()))) / 86_400_000);
  if (remaining < 0) return { text: `${plural(-remaining, "day")} overdue`, overdue: true };
  if (remaining === 0) return { text: "Due today", overdue: false };
  if (remaining === 1) return { text: "Due tomorrow", overdue: false };
  return { text: `Due ${contactDate(value)} · in ${plural(remaining, "day")}`, overdue: false };
}

/** North American numbers read as (437) 771-6460; anything else is shown as stored. */
export function formatPhone(value: string) {
  const digits = value.replace(/\D/g, "");
  const local = digits.length === 11 && digits.startsWith("1") ? digits.slice(1) : digits;
  return local.length === 10 ? `(${local.slice(0, 3)}) ${local.slice(3, 6)}-${local.slice(6)}` : value;
}

export type TouchContacts = { email?: string | null; phone?: string | null };
const recipientFor = (channel: LeadOutcomeChannel, contacts?: TouchContacts) =>
  (channel === "email" ? contacts?.email : channel === "phone" || channel === "text" ? contacts?.phone : null) || undefined;

export function OutreachTouchForm({ mode, onSave, onClose, prefill, demoLink, contacts }: {
  mode: "mark" | "log" | "backfill";
  onSave: (input: TouchInput) => Promise<void>;
  onClose: () => void;
  prefill?: Partial<TouchDetails> & { channel?: LeadOutcomeChannel };
  demoLink?: (channel: "email" | "text" | "instagram") => Promise<string>;
  /** The lead's own email and phone, used to fill "To" for the chosen channel. */
  contacts?: TouchContacts;
}) {
  const [channel, setChannel] = useState<LeadOutcomeChannel>(prefill?.channel || "email");
  const [outcome, setOutcome] = useState<LeadOutcomeValue>(
    mode === "log" && !prefill?.body && (!prefill?.channel || prefill.channel === "phone") ? "no_answer" : "message_sent",
  );
  const [date, setDate] = useState(day.format(new Date()));
  const [input, setInput] = useState<TouchDetails>(() => ({
    ...prefill, recipient: prefill?.recipient || recipientFor(prefill?.channel || "email", contacts),
  }));
  const changeChannel = (next: LeadOutcomeChannel) => {
    setChannel(next);
    // Swap "To" only while it still holds the address filled in for the previous channel.
    setInput((current) => !current.recipient || current.recipient === recipientFor(channel, contacts)
      ? { ...current, recipient: recipientFor(next, contacts) }
      : current);
  };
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
          <label>Channel<select value={channel} onChange={(event) => changeChannel(event.target.value as LeadOutcomeChannel)}>
            {Object.entries(channelLabels).filter(([key]) => key !== "other").map(([key, label]) => <option key={key} value={key}>{label}</option>)}
          </select></label>
          <label>Date<input type="date" required max={day.format(new Date())} value={date} onChange={(event) => setDate(event.target.value)} /></label>
          <label>Result<select value={outcome} onChange={(event) => setOutcome(event.target.value as LeadOutcomeValue)}>
            {Object.entries(touchResults).filter(([key]) => mode === "log" || key !== "no_answer").map(([key, label]) => <option key={key} value={key}>{label}</option>)}
          </select></label>
        </div>
        <details open={Boolean(prefill?.subject || prefill?.body) || undefined}>
          {/* Collapsed, the summary still shows who it went to so prefilled values are visible. */}
          <summary>Message details{input.recipient ? <span className="contacted-summary-hint"> · To {input.recipient}</span> : null}</summary>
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

export function ContactedOutreach({ api, lead, onChanged, demo, drafts, businessJson }: {
  api: ApiClient;
  lead: DiscoveryResult;
  onChanged?: () => Promise<void>;
  demo?: LeadDemo | null;
  drafts?: GeneratedOutreach["channels"];
  businessJson?: ReactNode;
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
  const [activeChannel, setActiveChannel] = useState<LeadOutcomeChannel | null>(null);
  const [jsonOpen, setJsonOpen] = useState(false);
  const tabId = useId();
  const moreMenu = useRef<HTMLDetailsElement>(null);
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
  const loggedTouch = (outcomes: string[]) => timeline.some((event) => outcomes.includes(event.outcome) && event.channel !== "other");
  // Same rule as the API: only a sent message, voicemail or conversation can be awaiting a reply.
  const hasOutreach = loggedTouch(["contacted", "message_sent", "reached", "voicemail"]);
  const hasAttempt = hasOutreach || loggedTouch(["no_answer"]);
  const loggedChannels = new Set(timeline
    .filter((event) => event.outcome !== "reminder" && event.outcome !== "demo_visit")
    .map((event) => event.channel));
  const channels: LeadOutcomeChannel[] = channelOrder.filter((name) => loggedChannels.has(name));
  const selectedChannel = activeChannel && channels.includes(activeChannel) ? activeChannel : channels[0];
  const touchesByToken = new Map(timeline.flatMap((event) => {
    const token = event.details?.touch_token;
    return token && event.outcome !== "demo_visit" ? [[token, event] as const] : [];
  }));
  const channelEvents = timeline.filter((event) => {
    const original = event.outcome === "demo_visit" && event.details?.touch_token
      ? touchesByToken.get(event.details.touch_token)
      : undefined;
    const eventChannel = original?.channel || event.channel;
    return (channels.includes(eventChannel) ? eventChannel : channels[0]) === selectedChannel;
  });
  const due = reminder ? followUpDue(reminder.due_at) : null;
  const nextChannel = reminder?.channel;
  const followUpSubject = nextChannel === "email" ? drafts?.email?.follow_up_subject : undefined;
  const followUpBody = nextChannel === "email" ? drafts?.email?.follow_up_body
    : nextChannel === "text" ? drafts?.sms?.follow_up
    : nextChannel === "instagram" ? drafts?.instagram?.follow_up : undefined;

  const saveTouch = async (input: TouchInput) => {
    await api.recordOutreachTouch(leadId, input);
    setData(await api.getOutreachStatus(leadId));
    setActiveChannel(input.channel);
    await onChanged?.();
  };
  const changeReminder = (input: FollowUpInput) => update(() => api.changeFollowUp(leadId, input));
  const openReminder = (mode: "schedule" | "snooze") => {
    setChannel(reminder?.channel || data?.suggestion?.channel || (lead.contact_email ? "email" : "phone"));
    setDueDate(mode === "snooze" && reminder ? day.format(asUtc(reminder.due_at)) : data?.suggestion?.date || day.format(new Date()));
    setReminderMode(mode);
  };
  const openTouch = (mode: "log" | "backfill") => {
    setPrefill(selectedChannel ? { channel: selectedChannel } : undefined);
    setLogMode(mode);
  };

  return (
    <>
      {channels.length || businessJson || demo?.url ? (
        <div className="contacted-channel-bar">
          {channels.length ? (
            <div className="outreach-workspace-tabs" role="tablist" aria-label="Outreach channels">
              {channels.map((name, index) => (
                <button type="button" role="tab" key={name} id={`${tabId}-${name}`}
                  className={name === selectedChannel ? "active" : undefined}
                  aria-selected={name === selectedChannel} aria-controls={`${tabId}-messages`}
                  tabIndex={name === selectedChannel ? 0 : -1}
                  onClick={() => setActiveChannel(name)}
                  onKeyDown={(event) => {
                    const nextIndex = event.key === "ArrowRight" ? (index + 1) % channels.length
                      : event.key === "ArrowLeft" ? (index + channels.length - 1) % channels.length
                      : event.key === "Home" ? 0 : event.key === "End" ? channels.length - 1 : -1;
                    if (nextIndex === -1) return;
                    event.preventDefault();
                    const next = channels[nextIndex];
                    setActiveChannel(next);
                    event.currentTarget.parentElement?.querySelector<HTMLButtonElement>(
                      `[data-channel="${next}"]`,
                    )?.focus();
                  }}
                  data-channel={name}>
                  {channelLabels[name]}
                </button>
              ))}
            </div>
          ) : null}
          {businessJson || demo?.url ? (
            <details className="contacted-channel-more" ref={moreMenu}
              onBlur={(event) => {
                if (!event.currentTarget.contains(event.relatedTarget)) event.currentTarget.open = false;
              }}
              onKeyDown={(event) => {
                if (event.key === "Escape") {
                  event.currentTarget.open = false;
                  event.currentTarget.querySelector("summary")?.focus();
                }
              }}>
              <summary aria-label="More lead details" title="More lead details"><Ellipsis size={18} aria-hidden /></summary>
              <div>
                {businessJson ? <button type="button" onClick={() => {
                  if (moreMenu.current) moreMenu.current.open = false;
                  setJsonOpen(true);
                }}>Business JSON</button> : null}
                {demo?.url ? <a href={demo.url} target="_blank" rel="noreferrer" onClick={() => {
                  if (moreMenu.current) moreMenu.current.open = false;
                }}>Open demo <ExternalLink size={12} /></a> : null}
              </div>
            </details>
          ) : null}
        </div>
      ) : null}
      {!data && !error ? <div className="outreach-template-status" role="status">Loading outreach…</div> : (
        <div className="outreach-history-canvas contacted-workflow">
          <div className="contacted-status-line">
            <label>Status<select aria-label="Outreach status" value={stage} disabled={busy || !data} onChange={(event) => {
              const value = event.target.value as OutreachStage;
              if (value === "lost") { setLostOpen(true); return; }
              const outcome: Partial<Record<OutreachStage, LeadOutcomeValue>> = {
                awaiting_reply: "awaiting_reply", replied: "replied", call_booked: "meeting_booked", won: "won", no_reply: "no_response",
              };
              if (outcome[value]) void update(async () => { await api.recordOutreachTouch(leadId, { outcome: outcome[value]!, channel: "other" }); });
            }}>
              {derivedStages.has(stage) ? <option value={stage} disabled>{outreachStages[stage]}</option> : null}
              {selectableStages.map((key) => (
                <option key={key} value={key} disabled={!hasOutreach && replyStages.has(key)}
                  title={!hasOutreach && replyStages.has(key) ? "Log a sent message, voicemail or conversation first" : undefined}>
                  {outreachStages[key]}
                </option>
              ))}
            </select></label>
            {selectedChannel === "email" && (lead.contact_email && lead.verification_status !== "invalid"
              ? <a href={`mailto:${lead.contact_email}`}>{lead.contact_email}</a>
              : <small>{lead.contact_email ? "Email marked invalid" : "Email unavailable"}</small>)}
            {(selectedChannel === "phone" || selectedChannel === "text") && lead.contact_phone
              ? <a href={`${selectedChannel === "text" ? "sms" : "tel"}:${lead.contact_phone}`}>{formatPhone(lead.contact_phone)}</a> : null}
          </div>
          {(reminder || !closed) && data ? (
            <section className="contacted-next" aria-label="Next follow-up">
              <div><CalendarClock size={16} /><strong>Next follow-up</strong>
                {reminder && due ? (
                  <span className={due.overdue ? "is-overdue" : undefined}>
                    {channelLabels[reminder.channel]} · {due.text}{due.overdue ? ` (${contactDate(reminder.due_at)})` : ""}
                  </span>
                ) : <span>Choose a reminder</span>}</div>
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
          {error ? <p role="alert">{error}</p> : null}
          <section className="outreach-contact-log" id={`${tabId}-messages`}
            role={selectedChannel ? "tabpanel" : undefined}
            aria-labelledby={selectedChannel ? `${tabId}-${selectedChannel}` : undefined}>
            <header>
              <div className="contacted-actions">
                {data && !hasOutreach ? <button type="button" onClick={() => openTouch("backfill")}>Log past outreach</button> : null}
                <button type="button" onClick={() => openTouch("log")}><Plus size={14} />Log touch</button>
              </div>
            </header>
            {data && !hasAttempt ? (
              <p className="contacted-empty">No outreach logged yet.</p>
            ) : null}
            <ol className="outreach-contact-timeline">
              {channelEvents.map((event) => {
                const details = event.details;
                const original = event.outcome === "demo_visit" && details?.touch_token
                  ? touchesByToken.get(details.touch_token)
                  : undefined;
                const label = event.outcome === "demo_visit"
                  ? details?.visit_class === "likely_automated" ? "Demo visit · likely automated" : "Demo visited"
                  : event.outcome === "reminder" ? `Follow-up · ${details?.reminder_action || "scheduled"}`
                  : eventLabels[event.outcome] || outreachStages.awaiting_reply;
                const link = publicLink(details?.demo_url);
                return <li key={event.id}>
                  <span className="outreach-contact-dot" />
                  <div><strong>{label}</strong>
                    <span>{[contactDate(event.occurred_at),
                      event.channel === "other" || event.channel === selectedChannel ? null : channelLabels[event.channel],
                      [details?.sender, details?.recipient].filter(Boolean).join(" → ")].filter(Boolean).join(" · ")}</span>
                    {details?.subject ? <p className="contacted-message-subject">{details.subject}</p> : null}
                    {details?.body ? <p className="contacted-message">{details.body}</p> : null}
                    {event.outcome === "message_sent" && !details?.body ? <p>No message text was saved.</p> : null}
                    {event.note ? <p>{event.note}</p> : null}
                    {details?.reason ? <p>{details.reason}</p> : null}
                    {event.follow_up_at ? <em>Due {contactDate(event.follow_up_at)}</em> : null}
                    {event.outcome === "demo_visit" ? (
                      <span>{original ? `From outreach on ${contactDate(original.occurred_at)}` : "No exact outreach match"}
                        {details?.duration_seconds ? ` · ${details.duration_seconds}s` : ""}</span>
                    ) : null}
                    {link ? <a href={link} target="_blank" rel="noreferrer"><ExternalLink size={12} /> Demo link</a> : null}
                  </div>
                </li>;
              })}
            </ol>
          </section>
          {reminder && followUpBody ? (
            <details className="outreach-contact-log contacted-follow-up-draft">
              <summary>{channelLabels[reminder.channel]} follow-up draft</summary>
              {followUpSubject ? <strong>{followUpSubject}</strong> : null}
              <p className="contacted-message">{followUpBody}</p>
              <div className="contacted-actions">
                <button type="button" className="secondary" onClick={() => void navigator.clipboard
                  .writeText([followUpSubject, followUpBody].filter(Boolean).join("\n\n"))
                  .catch(() => setError("Could not copy the follow-up draft."))}>Copy</button>
                <button type="button" className="secondary" onClick={() => {
                  setPrefill({ channel: reminder.channel, subject: followUpSubject, body: followUpBody,
                    recipient: recipientFor(reminder.channel, { email: lead.contact_email, phone: lead.contact_phone }) });
                  setLogMode("log");
                }}>Log follow-up</button>
              </div>
            </details>
          ) : null}
        </div>
      )}
      {jsonOpen && businessJson ? (
        <Modal title="Business JSON" className="contacted-json-dialog" onClose={() => setJsonOpen(false)}>
          {businessJson}
        </Modal>
      ) : null}
      {logMode ? <OutreachTouchForm mode={logMode} onSave={saveTouch}
        prefill={prefill} contacts={{ email: lead.verification_status === "invalid" ? null : lead.contact_email, phone: lead.contact_phone }}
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
    </>
  );
}
