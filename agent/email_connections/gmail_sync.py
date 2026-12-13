from __future__ import annotations

from base64 import urlsafe_b64decode
from datetime import datetime, timedelta, timezone
from email.utils import getaddresses
from hashlib import sha256
import re

import httpx
from bs4 import BeautifulSoup
from sqlalchemy import func, or_, select

from db.models import EmailConnectionModel, LeadModel, LeadOutcomeModel, MessageModel, ProductModel
from demo_sites.attribution import find_tracked_demo_link, touch_token
from email_connections.crypto import TokenCipher
from job_queue.repository import QueueRepository
from job_queue.schemas import JobType
from outcomes.follow_ups import REPLYABLE, aware
from outcomes.schemas import LeadOutcome, LeadOutcomeCreate, OutcomeChannel, OutcomeSource
from outcomes.service import OutcomeService
from products.integrations import integration_enabled
from shared.errors import ConfigurationError, NotFoundError
from shared.utils import utcnow

SYNC_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
SYNC_INTERVAL = timedelta(minutes=10)
RFC_MESSAGE_ID = re.compile(r"<[^<>\s]+>")


def enqueue_mailbox(session, connection: EmailConnectionModel) -> None:
    if connection.disconnected_at or SYNC_SCOPE not in connection.scopes:
        raise ConfigurationError("Reconnect Gmail and grant inbox read access.")
    if (connection.sync_state or {}).get("paused"):
        raise ConfigurationError("Resume Gmail sync before requesting a sync.")
    QueueRepository(session).enqueue_once(
        JobType.GMAIL_SYNC, {"connection_id": connection.id}, dedupe_key=connection.id,
    )


def enqueue_due_mailboxes(session) -> None:
    connections = session.scalars(select(EmailConnectionModel).where(
        EmailConnectionModel.provider == "gmail", EmailConnectionModel.disconnected_at.is_(None),
    )).all()
    for connection in connections:
        if SYNC_SCOPE not in connection.scopes:
            continue
        state = connection.sync_state or {}
        if state.get("paused"):
            continue
        last = state.get("last_attempt")
        if last and datetime.fromisoformat(last) > utcnow() - SYNC_INTERVAL:
            continue
        enqueue_mailbox(session, connection)


def _mailbox(session, connection_id: str, settings) -> tuple[dict, httpx.Client]:
    connection = session.get(EmailConnectionModel, connection_id)
    if not connection or connection.disconnected_at or SYNC_SCOPE not in connection.scopes:
        raise ConfigurationError("Gmail sync is disconnected.")
    snapshot = {
        "workspace": connection.workspace_id, "email": connection.email_address.lower(),
        "connected_at": connection.connected_at, "state": dict(connection.sync_state or {}),
    }
    token = TokenCipher(settings.google_token_encryption_key).decrypt(connection.encrypted_refresh_token)
    session.rollback()
    response = httpx.post(settings.google_oauth_token_url, data={
        "client_id": settings.google_oauth_client_id, "client_secret": settings.google_oauth_client_secret,
        "grant_type": "refresh_token", "refresh_token": token,
    }, timeout=settings.request_timeout_seconds)
    if response.status_code in {400, 401, 403}:
        raise ConfigurationError("Gmail access expired. Reconnect Gmail to resume sync.")
    response.raise_for_status()
    return snapshot, httpx.Client(
        base_url=settings.gmail_api_base_url.rstrip("/") + "/users/me/",
        headers={"Authorization": f"Bearer {response.json()['access_token']}"},
        timeout=settings.request_timeout_seconds,
    )


def _get(client, path: str, **params):
    response = client.get(path, params=params)
    response.raise_for_status()
    return response.json()


def _messages(client, params: dict):
    for _ in range(10):
        page = _get(client, "messages", maxResults=50, **params)
        yield from (message["id"] for message in page.get("messages", []))
        if not (token := page.get("nextPageToken")):
            break
        params = {**params, "pageToken": token}


def _changes(client, cursor: str) -> tuple[str, list[str]]:
    ids = set()
    params = {"startHistoryId": cursor, "historyTypes": "messageAdded"}
    while True:
        page = _get(client, "history", **params)
        for event in page.get("history", []):
            ids.update(item["message"]["id"] for item in event.get("messagesAdded", []))
        if not (token := page.get("nextPageToken")):
            return page.get("historyId", cursor), sorted(ids)
        params["pageToken"] = token


def _decoded(payload: dict) -> str:
    raw = payload.get("body", {}).get("data", "")
    try:
        return urlsafe_b64decode(raw + "=" * (-len(raw) % 4)).decode(errors="replace")[:20000]
    except ValueError:
        return ""


def _parts(payload: dict):
    yield payload
    for node in payload.get("parts", []):
        yield from _parts(node)


def _body_parts(payload: dict):
    if payload.get("filename"):
        return
    mime_type = payload.get("mimeType", "")
    if mime_type in {"text/plain", "text/html"}:
        yield mime_type, _decoded(payload)
    elif mime_type.startswith("multipart/"):
        for node in payload.get("parts", []):
            yield from _body_parts(node)


def _body_and_demo(payload: dict, fallback: str, *, sent: bool) -> tuple[str, str | None]:
    bodies = [(mime_type, text) for mime_type, text in _body_parts(payload) if text]
    plain = next((text for mime_type, text in bodies if mime_type == "text/plain"), "")
    unquoted = "\n".join(line for line in plain.splitlines() if not line.lstrip().startswith(">"))
    link = find_tracked_demo_link(unquoted) if sent else None
    if plain and (not sent or link):
        return plain, link
    html = next((text for mime_type, text in bodies if mime_type == "text/html"), "")
    if not html:
        return plain or fallback, None
    page = BeautifulSoup(html, "html.parser")
    for node in page.select("script, style, .gmail_quote, blockquote"):
        if node.parent is not None:
            node.decompose()
    if sent:
        link = next((href for anchor in page.select("a[href]")
                     if (href := anchor["href"]).startswith("https://") and touch_token(href)), None)
    return plain or page.get_text("\n", strip=True) or fallback, link


def _read(message: dict) -> dict:
    payload = message.get("payload", {})
    headers = {h["name"].lower(): h["value"] for h in payload.get("headers", [])}
    sender = next((value.lower() for _, value in getaddresses([headers.get("from", "")]) if value), "")
    recipients = sorted({value.lower() for _, value in getaddresses([headers.get("to", "")]) if value})
    labels = message.get("labelIds", [])
    sent = "SENT" in labels
    body, demo = _body_and_demo(payload, message.get("snippet", "")[:20000], sent=sent)
    automatic = headers.get("auto-submitted", "no").lower() != "no" or headers.get("precedence", "").lower() in {"bulk", "junk", "auto_reply"}
    parts = list(_parts(payload))
    delivery_report = next((part for part in parts if part.get("mimeType") == "message/delivery-status"), None)
    bounce = sender.startswith(("mailer-daemon@", "postmaster@")) and delivery_report is not None
    reference_text = " ".join([headers.get("in-reply-to", ""), headers.get("references", "")])
    bounced_recipient = None
    if bounce:
        report = _decoded(delivery_report)
        recipient = re.search(r"(?im)^Final-Recipient:\s*rfc822;\s*(\S+)", report)
        if recipient:
            bounced_recipient = recipient.group(1).lower()
        original_headers = next((part for part in parts if part.get("mimeType") == "text/rfc822-headers"), None)
        if original_headers:
            for match in re.findall(r"(?im)^Message-ID:\s*(<[^<>\s]+>)", _decoded(original_headers)):
                reference_text += " " + match
    return {
        "id": message["id"], "thread_id": message.get("threadId"),
        "occurred_at": datetime.fromtimestamp(int(message["internalDate"]) / 1000, timezone.utc),
        "sender": sender, "recipients": recipients, "subject": headers.get("subject", "")[:500],
        "body": body, "demo_url": demo, "touch_token": touch_token(demo),
        "sent": sent, "draft": "DRAFT" in labels, "automatic": automatic, "bounce": bounce,
        "rfc_message_id": next(iter(RFC_MESSAGE_ID.findall(headers.get("message-id", ""))), None),
        "references": RFC_MESSAGE_ID.findall(reference_text), "bounced_recipient": bounced_recipient,
    }


def _workspace_leads(session, workspace):
    return select(LeadModel).join(ProductModel, ProductModel.id == LeadModel.product_id).where(
        ProductModel.workspace_id == workspace,
        ProductModel.archived_at.is_(None),
        func.coalesce(ProductModel.integration_preferences["gmail_activity"].as_boolean(), True),
        or_(LeadModel.shortlisted_at.is_not(None), LeadModel.last_contacted_at.is_not(None)),
    )


def _match(session, workspace, mailbox, data):
    eligible = _workspace_leads(session, workspace)
    provider_leads = select(MessageModel.lead_id).where(MessageModel.provider_message_id.in_([data["id"], f"gmail:{data['id']}"]))
    outcome_fields = (
        ("provider_message_id", data["id"]),
        ("touch_token", data["touch_token"]),
        ("thread_id", data["thread_id"]),
    )
    for field, value in outcome_fields:
        if not value:
            continue
        linked = select(LeadOutcomeModel.lead_id).where(
            LeadOutcomeModel.workspace_id == workspace,
            LeadOutcomeModel.details[field].as_string().in_(
                [value, f"gmail:{value}"] if field == "provider_message_id" else [value]
            ),
        )
        if field == "touch_token":
            linked = linked.where(LeadOutcomeModel.outcome.in_(REPLYABLE))
        scope = LeadModel.id.in_(linked)
        if field == "provider_message_id":
            scope = or_(scope, LeadModel.id.in_(provider_leads))
        matches = session.scalars(eligible.where(scope)).all()
        if matches:
            return matches
    if refs := data.get("references"):
        matches = session.scalars(eligible.where(LeadModel.id.in_(select(LeadOutcomeModel.lead_id).where(
            LeadOutcomeModel.workspace_id == workspace,
            LeadOutcomeModel.details["rfc_message_id"].as_string().in_(refs),
        )))).all()
        if matches:
            return matches
    if not data["sent"] or len(data["recipients"]) != 1:
        return []
    if data["thread_id"]:
        draft = MessageModel.generation_context["gmail_draft"]
        linked = select(MessageModel.lead_id).where(
            MessageModel.channel == "outreach_package",
            draft["thread_id"].as_string() == data["thread_id"],
            draft["mailbox"].as_string() == mailbox,
            draft["recipient"].as_string() == data["recipients"][0],
        )
        matches = session.scalars(eligible.where(LeadModel.id.in_(linked))).all()
        if matches:
            return matches
    return session.scalars(eligible.where(
        func.lower(LeadModel.contact_email).in_(data["recipients"]),
        LeadModel.created_at <= data["occurred_at"],
    )).all()


def _store(session, snapshot, lead, data, *, backfill=False):
    product = session.get(ProductModel, lead.product_id, populate_existing=True)
    if not product or not integration_enabled(product, "gmail_activity"):
        return
    workspace = snapshot["workspace"]
    mailbox = snapshot["email"]
    event_key = f"gmail:{sha256(mailbox.encode()).hexdigest()[:24]}:{data['id']}"
    existing = session.scalar(select(LeadOutcomeModel).where(
        LeadOutcomeModel.workspace_id == workspace, LeadOutcomeModel.event_key == event_key,
    ))
    if existing:
        return
    recipient = next((email for email in data["recipients"] if email == (lead.contact_email or "").lower()), None)
    if data["sent"] and not recipient and len(data["recipients"]) == 1:
        recipient = data["recipients"][0]
    details = {
        "sender": data["sender"], "recipient": recipient or (mailbox if not data["sent"] else None),
        "subject": data["subject"], "body": data["body"], "demo_url": data["demo_url"],
        "touch_token": data["touch_token"], "provider_message_id": data["id"], "thread_id": data["thread_id"],
        "rfc_message_id": data.get("rfc_message_id"),
    }
    if data["sent"]:
        candidates = session.scalars(select(LeadOutcomeModel).where(
            LeadOutcomeModel.lead_id == lead.id, LeadOutcomeModel.channel == "email",
            LeadOutcomeModel.outcome.in_([LeadOutcome.MESSAGE_SENT, LeadOutcome.CONTACTED]),
            LeadOutcomeModel.occurred_at >= data["occurred_at"] - timedelta(days=1),
            LeadOutcomeModel.occurred_at <= data["occurred_at"] + timedelta(days=1),
        )).all()
        matches = [
            event for event in candidates
            if (event.details or {}).get("provider_message_id") in {data["id"], f"gmail:{data['id']}"}
            or (not (event.details or {}).get("provider_message_id")
                and ((data["touch_token"] and (event.details or {}).get("touch_token") == data["touch_token"])
                     or (recipient and str((event.details or {}).get("recipient") or "").lower() == recipient
                         and data["subject"] and (event.details or {}).get("subject") == data["subject"])))
        ]
        if len(matches) == 1:
            event = matches[0]
            event.event_key = event_key
            event.details = {**(event.details or {}), **{key: value for key, value in details.items() if value}}
            session.flush()
            return
    if not data["sent"] and not data["bounce"] and data["sender"] != (lead.contact_email or "").lower():
        sent_recipients = select(LeadOutcomeModel.details["recipient"].as_string()).where(
            LeadOutcomeModel.lead_id == lead.id,
            LeadOutcomeModel.workspace_id == workspace,
            LeadOutcomeModel.channel == OutcomeChannel.EMAIL,
            LeadOutcomeModel.outcome.in_(REPLYABLE),
        )
        sent_links = []
        if data["thread_id"]:
            sent_links.append(LeadOutcomeModel.details["thread_id"].as_string() == data["thread_id"])
        if references := data.get("references"):
            sent_links.append(LeadOutcomeModel.details["rfc_message_id"].as_string().in_(references))
        if not sent_links or data["sender"] not in session.scalars(sent_recipients.where(or_(*sent_links))):
            return
    outcome = (
        LeadOutcome.MESSAGE_SENT if data["sent"] else LeadOutcome.BOUNCED if data["bounce"]
        else LeadOutcome.AUTO_REPLY if data["automatic"] else LeadOutcome.REPLIED
    )
    if data["bounce"]:
        details["recipient"] = data.get("bounced_recipient") or lead.contact_email
    OutcomeService(session, workspace_id=workspace).record(lead.id, LeadOutcomeCreate(
        outcome=outcome, channel=OutcomeChannel.EMAIL, source=OutcomeSource.REPLY_SYNC,
        occurred_at=data["occurred_at"], details=details, event_key=event_key,
        mark_contacted=data["sent"] and lead.contact_policy_status == "allowed",
        backfill=backfill,
    ), commit=False)


def _apply(session, snapshot, data, pending, *, backfill=False):
    if data.get("draft") or (data["sent"] and not data["recipients"]):
        return False
    matches = _match(session, snapshot["workspace"], snapshot["email"], data)
    if len(matches) == 1:
        _store(session, snapshot, matches[0], data, backfill=backfill)
        pending.pop(data["id"], None)
        return True
    if len(matches) > 1:
        pending[data["id"]] = {
            "id": data["id"], "subject": data["subject"], "sender": data["sender"],
            "occurred_at": data["occurred_at"].isoformat(),
            "leads": [{"id": lead.id, "name": lead.company_name} for lead in matches],
        }
    return False


def sync_mailbox(session, settings, connection_id: str) -> None:
    connection = session.get(EmailConnectionModel, connection_id)
    if (not connection or connection.disconnected_at or SYNC_SCOPE not in connection.scopes
            or (connection.sync_state or {}).get("paused")):
        return
    connection.sync_state = {**(connection.sync_state or {}), "last_attempt": utcnow().isoformat()}
    session.commit()
    try:
        snapshot, client = _mailbox(session, connection_id, settings)
        with client:
            cursor = snapshot["state"].get("cursor")
            pending = {item["id"]: item for item in snapshot["state"].get("pending", [])}
            backfill = not cursor
            if cursor:
                try:
                    next_cursor, ids = _changes(client, cursor)
                except httpx.HTTPStatusError as exc:
                    if exc.response.status_code != 404:
                        raise
                    backfill = True
            if backfill:
                next_cursor = _get(client, "profile")["historyId"]
                ids = list(_messages(client, {"labelIds": "SENT", "q": "newer_than:30d"}))
            imported_threads = set()
            messages = []
            for message_id in ids:
                try:
                    messages.append(_read(_get(client, f"messages/{message_id}", format="full")))
                except httpx.HTTPStatusError as exc:
                    if exc.response.status_code != 404:
                        raise
            messages.sort(key=lambda item: (not item["sent"], item["occurred_at"]))
            for data in messages:
                connection = session.get(EmailConnectionModel, connection_id, with_for_update=True, populate_existing=True)
                if not connection or not _current_connection(connection, snapshot):
                    session.rollback()
                    return
                matched = _apply(session, snapshot, data, pending, backfill=backfill)
                session.commit()
                if backfill and matched and data["thread_id"]:
                    imported_threads.add(data["thread_id"])
            for thread_id in imported_threads:
                thread = _get(client, f"threads/{thread_id}", format="full")
                connection = session.get(EmailConnectionModel, connection_id, with_for_update=True, populate_existing=True)
                if not connection or not _current_connection(connection, snapshot):
                    session.rollback()
                    return
                for message in thread.get("messages", []):
                    data = _read(message)
                    if not data["sent"]:
                        _apply(session, snapshot, data, pending, backfill=True)
                session.commit()
            connection = session.get(EmailConnectionModel, connection_id, with_for_update=True, populate_existing=True)
            if not connection or not _current_connection(connection, snapshot):
                session.rollback()
                return
            connection.sync_state = {**connection.sync_state, "cursor": next_cursor,
                                     "pending": list(pending.values())[-100:], "last_synced_at": utcnow().isoformat(), "error": None}
            session.commit()
    except (httpx.HTTPError, ConfigurationError, KeyError, ValueError) as exc:
        session.rollback()
        connection = session.get(EmailConnectionModel, connection_id)
        if not connection or connection.disconnected_at:
            return
        connection.sync_state = {**(connection.sync_state or {}), "error": (
            exc.message if isinstance(exc, ConfigurationError) else "Gmail sync did not finish. Retry or reconnect Gmail."
        )}
        session.commit()
        if not isinstance(exc, ConfigurationError):
            raise ConfigurationError("Gmail synchronization failed.") from None


def _current_connection(connection: EmailConnectionModel, snapshot: dict) -> bool:
    return (
        not connection.disconnected_at
        and not (connection.sync_state or {}).get("paused")
        and aware(connection.connected_at) == aware(snapshot["connected_at"])
    )


def link_mailbox_message(session, settings, connection_id: str, message_id: str, lead_id: str) -> None:
    snapshot, client = _mailbox(session, connection_id, settings)
    with client:
        choice = next((item for item in snapshot["state"].get("pending", []) if item["id"] == message_id), None)
        if not choice or not any(item["id"] == lead_id for item in choice["leads"]):
            raise NotFoundError("This message is not awaiting a match to that lead.")
        data = _read(_get(client, f"messages/{message_id}", format="full"))
        thread = (
            _get(client, f"threads/{data['thread_id']}", format="full").get("messages", [])
            if data["sent"] and data["thread_id"] else []
        )
    connection = session.get(EmailConnectionModel, connection_id, with_for_update=True, populate_existing=True)
    lead = session.scalar(_workspace_leads(session, snapshot["workspace"]).where(LeadModel.id == lead_id))
    if not lead or not connection or connection.disconnected_at or connection.connected_at != snapshot["connected_at"]:
        raise NotFoundError("The mailbox or lead is unavailable.")
    _store(session, snapshot, lead, data, backfill=True)
    for message in thread:
        related = _read(message)
        if not related["sent"]:
            _store(session, snapshot, lead, related, backfill=True)
    connection.sync_state = {**connection.sync_state, "pending": [
        item for item in connection.sync_state.get("pending", []) if item["id"] != message_id
    ]}
    session.commit()
