import { useEffect, useId, useRef, useState } from "react";
import type { ReactNode } from "react";
import { Ellipsis, ExternalLink, FileText, Instagram, Mail, MapPin, MessageCircle, Phone, Plus } from "lucide-react";
import type { ApiClient } from "../api/client";
import type {
  ContactedDraftContent, DiscoveryResult, FollowUpDraftChannel, FollowUpInput, GeneratedOutreach, LeadDemo, LeadOutcomeChannel, LeadOutcomeRecord, LeadOutcomeValue,
  OutreachStage, OutreachStatus, TouchDetails, TouchInput,
} from "../types/domain";
import { Modal } from "../shared-ui";
import { ContactedDraftComposer } from "./ContactedDraftComposer";
import { SmsSendControl, smsStatusLabels } from "./SmsSendControl";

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
const selectableStages = (Object.keys(outreachStages) as OutreachStage[]).filter((stage) => !derivedStages.has(stage));
const stageOutcomes: Partial<Record<OutreachStage, LeadOutcomeValue>> = {
  awaiting_reply: "awaiting_reply", replied: "replied", call_booked: "meeting_booked", won: "won", no_reply: "no_response",
};
const channelLabels: Record<LeadOutcomeChannel, string> = {
  email: "Email", phone: "Call", text: "Text", instagram: "Instagram",
  visit: "Visit", contact_form: "Contact form", other: "Other",
};
const channels = ["email", "text", "instagram", "phone", "contact_form", "visit"] as const;
type OutreachChannel = (typeof channels)[number];
const isOutreachChannel = (channel: LeadOutcomeChannel): channel is OutreachChannel => channels.some((name) => name === channel);
const channelIcons = {
  email: Mail, text: MessageCircle, instagram: Instagram, phone: Phone, contact_form: FileText, visit: MapPin,
};

export function OutreachChannelTabs<Channel extends string>({ channels, label, selected, tabId, onSelect }: {
  channels: readonly Channel[];
  label: (channel: Channel) => string;
  selected: Channel;
  tabId: string;
  onSelect: (channel: Channel) => void;
}) {
  return (
    <div className="outreach-workspace-tabs" role="tablist" aria-label="Outreach channels">
      {channels.map((channel, index) => (
        <button type="button" role="tab" key={channel} id={`${tabId}-${channel}`}
          className={channel === selected ? "active" : undefined}
          aria-selected={channel === selected} aria-controls={`${tabId}-messages`}
          tabIndex={channel === selected ? 0 : -1}
          onClick={() => onSelect(channel)}
          onKeyDown={(event) => {
            const nextIndex = event.key === "ArrowRight" ? (index + 1) % channels.length
              : event.key === "ArrowLeft" ? (index + channels.length - 1) % channels.length
              : event.key === "Home" ? 0 : event.key === "End" ? channels.length - 1 : -1;
            if (nextIndex === -1) return;
            event.preventDefault();
            const next = channels[nextIndex];
            onSelect(next);
            event.currentTarget.parentElement?.querySelector<HTMLButtonElement>(
              `[data-channel="${next}"]`,
            )?.focus();
          }}
          data-channel={channel}>
          {label(channel)}
        </button>
      ))}
    </div>
  );
}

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

export function OutreachTouchForm({ mode, onSave, onClose, prefill, demoLink, contacts, fixedChannel }: {
  mode: "mark" | "log" | "backfill";
  onSave: (input: TouchInput) => Promise<void>;
  onClose: () => void;
  prefill?: Partial<TouchDetails> & { channel?: LeadOutcomeChannel };
  demoLink?: (channel: "email" | "text" | "instagram") => Promise<string>;
  /** The lead's own email and phone, used to fill "To" for the chosen channel. */
  contacts?: TouchContacts;
  fixedChannel?: OutreachChannel;
}) {
  const [channel, setChannel] = useState<LeadOutcomeChannel>(fixedChannel || prefill?.channel || "email");
  const [outcome, setOutcome] = useState<LeadOutcomeValue>(
    mode === "log" && !prefill?.body && (!prefill?.channel || prefill.channel === "phone") ? "no_answer" : "message_sent",
  );
  const [date, setDate] = useState(day.format(new Date()));
  const [input, setInput] = useState<TouchDetails>(() => ({
    ...prefill, recipient: prefill?.recipient || recipientFor(channel, contacts),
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
  const title = fixedChannel ? `Log ${channelLabels[fixedChannel].toLowerCase()}`
    : mode === "mark" ? "Mark contacted" : mode === "backfill" ? "Log past outreach" : "Log touch";

  return (
    <Modal title={title} onClose={() => { if (!busy) onClose(); }}>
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
          {fixedChannel ? null : (
            <label>Channel<select value={channel} onChange={(event) => changeChannel(event.target.value as LeadOutcomeChannel)}>
              {channels.map((key) => <option key={key} value={key}>{channelLabels[key]}</option>)}
            </select></label>
          )}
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

function ContactTimeline({ entries }: { entries: { event: LeadOutcomeRecord; linkedTouch?: LeadOutcomeRecord }[] }) {
  return (
    <ol className="outreach-contact-timeline">
      {entries.map(({ event, linkedTouch }) => {
        const details = event.details;
        const label = details?.sms_status ? smsStatusLabels[details.sms_status]
          : event.outcome === "sms_opt_out" ? "SMS opt-out"
          : event.outcome === "demo_visit"
          ? details?.visit_class === "likely_automated" ? "Demo visit · likely automated" : "Demo visited"
          : event.outcome === "reminder" ? `Follow-up · ${details?.reminder_action || "scheduled"}`
          : eventLabels[event.outcome] || outreachStages.awaiting_reply;
        const link = publicLink(details?.demo_url);
        return <li key={event.id}>
          <span className="outreach-contact-dot" />
          <div><strong>{label}</strong>
            <span>{[contactDate(event.occurred_at),
              [details?.sender, details?.recipient].filter(Boolean).join(" → ")].filter(Boolean).join(" · ")}</span>
            {details?.subject ? <p className="contacted-message-subject">{details.subject}</p> : null}
            {details?.body ? <p className="contacted-message">{details.body}</p> : null}
            {event.outcome === "message_sent" && !details?.body ? <p>No message text was saved.</p> : null}
            {event.note ? <p>{event.note}</p> : null}
            {details?.reason ? <p>{details.reason}</p> : null}
            {event.follow_up_at ? <em>Due {contactDate(event.follow_up_at)}</em> : null}
            {event.outcome === "demo_visit" ? (
              <span>{linkedTouch ? `From outreach on ${contactDate(linkedTouch.occurred_at)}` : "No exact outreach match"}
                {details?.duration_seconds ? ` · ${details.duration_seconds}s` : ""}</span>
            ) : null}
            {link ? <a href={link} target="_blank" rel="noreferrer"><ExternalLink size={12} /> Demo link</a> : null}
          </div>
        </li>;
      })}
    </ol>
  );
}

function ContactedDraftCard({ draft, onCopyError }: {
  draft: ContactedDraftContent;
  onCopyError: (message: string) => void;
}) {
  const [copied, setCopied] = useState(false);
  return (
    <article className="contacted-draft-card">
      <div>
        <strong>Draft</strong>
        <button type="button" className="secondary" onClick={() => void navigator.clipboard
          .writeText([draft.subject, draft.body].filter(Boolean).join("\n\n"))
          .then(() => setCopied(true))
          .catch(() => onCopyError("Could not copy the draft."))}>{copied ? "Copied" : "Copy draft"}</button>
      </div>
      {draft.subject ? <p className="contacted-message-subject">{draft.subject}</p> : null}
      <p className="contacted-message">{draft.body}</p>
    </article>
  );
}

export function ContactedOutreach({ api, lead, onChanged, demo, drafts, instagramHandle, contactFormUrl, onGenerateFollowUp, businessJson }: {
  api: ApiClient;
  lead: DiscoveryResult;
  onChanged?: () => Promise<void>;
  demo?: LeadDemo | null;
  drafts?: GeneratedOutreach["channels"];
  instagramHandle?: string;
  contactFormUrl?: string;
  onGenerateFollowUp?: (channel: FollowUpDraftChannel) => Promise<void>;
  businessJson?: ReactNode;
}) {
  const leadId = lead.outreach_lead_id || lead.id;
  const [data, setData] = useState<OutreachStatus | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [prefill, setPrefill] = useState<TouchDetails & { channel: OutreachChannel }>();
  const [reminderMode, setReminderMode] = useState<"schedule" | "snooze" | null>(null);
  const [dueDate, setDueDate] = useState("");
  const [channel, setChannel] = useState<LeadOutcomeChannel>("email");
  const [lostOpen, setLostOpen] = useState(false);
  const [lostReason, setLostReason] = useState(0);
  const [lostNote, setLostNote] = useState("");
  const [activeChannel, setActiveChannel] = useState<OutreachChannel>();
  const [channelPickerOpen, setChannelPickerOpen] = useState(false);
  const [composeChannel, setComposeChannel] = useState<OutreachChannel>();
  const [openDetails, setOpenDetails] = useState<"json" | "history" | "status" | "follow-up">();
  const [smsNotice, setSmsNotice] = useState("");
  const [generatingFollowUp, setGeneratingFollowUp] = useState(false);
  const [expandedFollowUp, setExpandedFollowUp] = useState<FollowUpDraftChannel>();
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

  const update = async (send?: () => Promise<OutreachStatus | void>) => {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      setData(await send?.() || await api.getOutreachStatus(leadId));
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
  const email = lead.contact_email || lead.research?.contact_email;
  const validEmail = lead.verification_status === "invalid" ? undefined : email;
  const availableChannels: OutreachChannel[] = [];
  if (validEmail) availableChannels.push("email");
  if (lead.contact_phone) availableChannels.push("phone");
  if (instagramHandle) availableChannels.push("instagram");
  if (publicLink(contactFormUrl)) availableChannels.push("contact_form");
  // Same rule as the API: only a sent message, voicemail or conversation can be awaiting a reply.
  const outreachTouches = timeline.filter((event) => event.channel !== "other"
    && ["contacted", "message_sent", "reached", "voicemail"].includes(event.outcome));
  const hasOutreach = outreachTouches.length > 0;
  const packageDrafts: Partial<Record<OutreachChannel, ContactedDraftContent>> = {};
  if (drafts?.email?.body) packageDrafts.email = drafts.email;
  if (drafts?.sms?.initial) packageDrafts.text = { body: drafts.sms.initial };
  if (drafts?.instagram?.initial) packageDrafts.instagram = { body: drafts.instagram.initial };
  if (drafts?.call) {
    const body = [drafts.call.opener, ...drafts.call.talking_points, drafts.call.close].filter(Boolean).join("\n\n");
    if (body) packageDrafts.phone = { body };
  }
  // Only outreach records and drafts create tabs. Reminders and demo visits
  // can appear under existing channels without creating empty tabs.
  const hasChannelContent = (event: LeadOutcomeRecord): event is LeadOutcomeRecord & { channel: OutreachChannel } =>
    isOutreachChannel(event.channel) && event.outcome !== "reminder" && event.outcome !== "demo_visit";
  const channelActivity = timeline.filter(hasChannelContent);
  const visibleChannels = channels.filter((key) => packageDrafts[key] || channelActivity.some((event) => event.channel === key));
  const selectedChannel = activeChannel && visibleChannels.includes(activeChannel)
    ? activeChannel : channelActivity[0]?.channel || visibleChannels[0] || channels[0];
  const touchesByToken = new Map(outreachTouches.flatMap((event) => {
    const token = event.details?.touch_token;
    return token ? [[token, event] as const] : [];
  }));
  const entries = timeline.map((event) => {
    if (event.outcome !== "demo_visit") return { event, channel: event.channel };
    const linkedTouch = touchesByToken.get(event.details?.touch_token || "");
    return { event, linkedTouch, channel: linkedTouch?.channel || event.channel };
  });
  const channelEvents = entries.filter((entry) => entry.channel === selectedChannel && entry.event.outcome !== "draft_saved");
  const savedDrafts = channelActivity.filter((entry) => entry.channel === selectedChannel && entry.outcome === "draft_saved");
  const unassignedEvents = entries.filter((entry) => !entry.channel || !isOutreachChannel(entry.channel)
    || !visibleChannels.includes(entry.channel));
  const packageDraft = !savedDrafts.length && !channelEvents.length ? packageDrafts[selectedChannel] : undefined;
  const due = reminder ? followUpDue(reminder.due_at) : null;
  const followUpChannel = selectedChannel === "text" ? "sms"
    : selectedChannel === "email" || selectedChannel === "instagram" ? selectedChannel : undefined;
  const followUpSubject = followUpChannel === "email" ? drafts?.email?.follow_up_subject ?? undefined : undefined;
  const followUpBody = followUpChannel === "email" ? drafts?.email?.follow_up_body
    : followUpChannel ? drafts?.[followUpChannel]?.follow_up : undefined;

  const requestFollowUp = async (draftChannel: FollowUpDraftChannel) => {
    if (!onGenerateFollowUp || generatingFollowUp) return;
    setGeneratingFollowUp(true);
    setError("");
    try {
      await onGenerateFollowUp(draftChannel);
      setExpandedFollowUp(draftChannel);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not generate the follow-up.");
    } finally {
      setGeneratingFollowUp(false);
    }
  };

  const saveTouch = async (input: TouchInput) => {
    await api.recordOutreachTouch(leadId, input);
    setData(await api.getOutreachStatus(leadId));
    if (isOutreachChannel(input.channel)) setActiveChannel(input.channel);
    await onChanged?.();
  };
  const changeReminder = (input: FollowUpInput) => update(() => api.changeFollowUp(leadId, input));
  const openReminder = (mode: "schedule" | "snooze") => {
    if (moreMenu.current) moreMenu.current.open = false;
    setOpenDetails(undefined);
    setChannel(reminder?.channel || data?.suggestion?.channel || selectedChannel);
    setDueDate(mode === "snooze" && reminder ? day.format(asUtc(reminder.due_at)) : data?.suggestion?.date || day.format(new Date()));
    setReminderMode(mode);
  };
  const showDetails = (view: NonNullable<typeof openDetails>) => {
    if (moreMenu.current) moreMenu.current.open = false;
    setOpenDetails(view);
  };
  const chooseChannel = (next: OutreachChannel) => {
    setChannelPickerOpen(false);
    if (closed) setPrefill({ channel: next });
    else setComposeChannel(next);
  };

  return (
    <>
      <div className="contacted-channel-bar">
        {visibleChannels.length ? (
          <OutreachChannelTabs channels={visibleChannels} label={(name) => channelLabels[name]}
            selected={selectedChannel} tabId={tabId} onSelect={setActiveChannel} />
        ) : null}
        {data || businessJson || demo?.url || unassignedEvents.length ? (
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
                {data ? <button type="button" disabled={busy} onClick={() => showDetails("status")}>Update status</button> : null}
                {reminder ? (
                  <button type="button" disabled={busy} onClick={() => showDetails("follow-up")}>Manage follow-up</button>
                ) : data && !closed ? (
                  <button type="button" disabled={busy} onClick={() => openReminder("schedule")}>Schedule follow-up</button>
                ) : null}
                {unassignedEvents.length ? <button type="button" onClick={() => showDetails("history")}>Unassigned history</button> : null}
                {businessJson ? <button type="button" onClick={() => showDetails("json")}>Business JSON</button> : null}
                {demo?.url ? <a href={demo.url} target="_blank" rel="noreferrer" onClick={() => {
                  if (moreMenu.current) moreMenu.current.open = false;
                }}>Open demo <ExternalLink size={12} /></a> : null}
              </div>
            </details>
          ) : null}
        {visibleChannels.length ? (
          <button type="button" className="contacted-add-channel" aria-label="Add outreach" title="Add outreach"
            disabled={!data} onClick={() => setChannelPickerOpen(true)}><Plus size={17} aria-hidden="true" /></button>
        ) : null}
      </div>
      {!data && !error ? <div className="outreach-template-status" role="status">Loading outreach…</div> : (
        <div className="outreach-history-canvas contacted-workflow">
          {error ? <p role="alert">{error}</p> : null}
          {!visibleChannels.length && data ? (
            <div className="contacted-empty-actions">
              <p>No outreach logged for this business.</p>
              <div className="contacted-actions">
                {availableChannels.slice(0, 3).map((key) => {
                  const Icon = channelIcons[key];
                  return <button type="button" className="secondary" key={key} onClick={() => chooseChannel(key)}>
                    <Icon size={15} aria-hidden="true" />{channelLabels[key]}
                  </button>;
                })}
                <button type="button" className="secondary contacted-add-channel" aria-label="Add outreach" title="Add outreach"
                  onClick={() => setChannelPickerOpen(true)}><Plus size={17} aria-hidden="true" /></button>
              </div>
            </div>
          ) : visibleChannels.length ? <section className="outreach-contact-log" id={`${tabId}-messages`}
            role="tabpanel" aria-labelledby={`${tabId}-${selectedChannel}`}>
            <header>
              {selectedChannel === "email" && (validEmail
                ? <a href={`mailto:${validEmail}`}>{validEmail}</a>
                : <small>{email ? "Email marked invalid" : "Email unavailable"}</small>)}
              {(selectedChannel === "phone" || selectedChannel === "text") && lead.contact_phone
                ? <a href={`${selectedChannel === "text" ? "sms" : "tel"}:${lead.contact_phone}`}>{formatPhone(lead.contact_phone)}</a> : null}
              <div className="contacted-actions">
                {selectedChannel === "text" ? <SmsSendControl api={api} leadId={leadId} recipient={lead.contact_phone}
                  draft={drafts?.sms?.follow_up ?? undefined} onSent={(status) => {
                    setSmsNotice(smsStatusLabels[status]);
                    void update();
                  }} /> : null}
                <button type="button" disabled={!data} onClick={() => setPrefill({ channel: selectedChannel })}>
                  <Plus size={14} />Log {channelLabels[selectedChannel].toLowerCase()}
                </button>
              </div>
            </header>
            {selectedChannel === "text" && smsNotice ? <p role="status">{smsNotice}</p> : null}
            {savedDrafts.map((entry) => <ContactedDraftCard key={entry.id} draft={{
              subject: entry.details?.subject, body: entry.details?.body || "",
            }} onCopyError={setError} />)}
            {packageDraft ? <ContactedDraftCard draft={packageDraft} onCopyError={setError} /> : null}
            {channelEvents.length ? <ContactTimeline entries={channelEvents} /> : data && !savedDrafts.length && !packageDraft ? (
              <p className="contacted-empty">No activity logged for {channelLabels[selectedChannel]}.</p>
            ) : null}
            {followUpBody ? (
              <details className="contacted-follow-up-draft" open={expandedFollowUp === followUpChannel}>
                <summary>{channelLabels[selectedChannel]} follow-up draft</summary>
                {followUpSubject ? <strong>{followUpSubject}</strong> : null}
                <p className="contacted-message">{followUpBody}</p>
                <div className="contacted-actions">
                  <button type="button" className="secondary" onClick={() => void navigator.clipboard
                    .writeText([followUpSubject, followUpBody].filter(Boolean).join("\n\n"))
                    .catch(() => setError("Could not copy the follow-up draft."))}>Copy</button>
                  <button type="button" className="secondary" onClick={() => {
                    setPrefill({ channel: selectedChannel, subject: followUpSubject, body: followUpBody });
                  }}>Log follow-up</button>
                </div>
              </details>
            ) : followUpChannel && onGenerateFollowUp && drafts?.[followUpChannel] && !closed ? (
              <div className="contacted-actions contacted-follow-up-draft">
                <button type="button" className="secondary" disabled={generatingFollowUp}
                  onClick={() => void requestFollowUp(followUpChannel)}>
                  {generatingFollowUp ? "Generating follow-up…" : "Generate follow-up"}
                </button>
              </div>
            ) : null}
          </section> : null}
        </div>
      )}
      {channelPickerOpen ? (
        <Modal title="Add outreach" onClose={() => setChannelPickerOpen(false)}>
          <div className="contacted-actions contacted-channel-options">
            {channels.map((key) => {
              const Icon = channelIcons[key];
              return <button className="secondary" type="button" key={key} onClick={() => chooseChannel(key)}>
                <Icon size={15} aria-hidden="true" />{channelLabels[key]}
              </button>;
            })}
          </div>
        </Modal>
      ) : null}
      {composeChannel ? (
        <ContactedDraftComposer api={api} leadId={leadId} channel={composeChannel} label={channelLabels[composeChannel]}
          onClose={() => setComposeChannel(undefined)}
          onLog={() => {
            setPrefill({ channel: composeChannel });
            setComposeChannel(undefined);
          }}
          onSaved={(draft) => {
            setData((current) => current ? {
              ...current, timeline: [draft, ...current.timeline.filter((item) => item.id !== draft.id)],
            } : current);
            setActiveChannel(composeChannel);
            setComposeChannel(undefined);
          }} />
      ) : null}
      {openDetails === "json" && businessJson ? (
        <Modal title="Business JSON" className="contacted-json-dialog" onClose={() => setOpenDetails(undefined)}>
          {businessJson}
        </Modal>
      ) : null}
      {openDetails === "history" ? (
        <Modal title="Unassigned history" className="contacted-workflow" onClose={() => setOpenDetails(undefined)}>
          <ContactTimeline entries={unassignedEvents} />
        </Modal>
      ) : null}
      {openDetails === "status" ? (
        <Modal title="Update status" onClose={() => setOpenDetails(undefined)}>
          <div className="contacted-form">
            <p>Current status · <strong>{outreachStages[stage]}</strong></p>
            <div className="contacted-actions">
              {selectableStages.map((value) => (
                <button key={value} type="button" className="secondary"
                  disabled={busy || value === stage || (!hasOutreach && replyStages.has(value))}
                  title={!hasOutreach && replyStages.has(value) ? "Log a sent message, voicemail or conversation first" : undefined}
                  onClick={() => {
                    setOpenDetails(undefined);
                    if (value === "lost") {
                      setLostOpen(true);
                      return;
                    }
                    const outcome = stageOutcomes[value];
                    if (outcome) void update(async () => {
                      await api.recordOutreachTouch(leadId, { outcome, channel: "other" });
                    });
                  }}>
                  {outreachStages[value]}
                </button>
              ))}
            </div>
          </div>
        </Modal>
      ) : null}
      {openDetails === "follow-up" && reminder && due ? (
        <Modal title="Manage follow-up" onClose={() => setOpenDetails(undefined)}>
          <div className="contacted-form">
            <p>{channelLabels[reminder.channel]} · {due.text}{due.overdue ? ` (${contactDate(reminder.due_at)})` : ""}</p>
            <div className="contacted-actions">
              <button type="button" className="secondary" disabled={busy} onClick={() => {
                setOpenDetails(undefined);
                void changeReminder({ action: "done", reminder_id: reminder.id });
              }}>Done</button>
              <button type="button" className="secondary" disabled={busy} onClick={() => openReminder("snooze")}>Snooze</button>
              <button type="button" className="secondary" disabled={busy} onClick={() => {
                setOpenDetails(undefined);
                void changeReminder({ action: "skip", reminder_id: reminder.id });
              }}>Skip</button>
            </div>
          </div>
        </Modal>
      ) : null}
      {prefill ? <OutreachTouchForm mode="log" onSave={saveTouch} fixedChannel={prefill.channel}
        prefill={prefill} contacts={{ email: validEmail, phone: lead.contact_phone }}
        demoLink={demo?.tracking_available && demo.approved_at
          ? async (channel) => (await api.createDemoTrackingLink(leadId, channel)).url : undefined}
        onClose={() => setPrefill(undefined)} /> : null}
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
