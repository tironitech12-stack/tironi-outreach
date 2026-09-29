"""Sincroniza respostas da caixa de entrada sem armazenar o corpo dos e-mails."""

from datetime import datetime, timedelta, timezone
from email import message_from_bytes, policy
from email.header import decode_header, make_header
from email.utils import getaddresses
import hashlib
import imaplib
import re


REPLY_PREFIX = re.compile(r"^\s*((re|res|enc|fw|fwd)\s*:\s*)+", re.IGNORECASE)


def decoded_header(value: str | None) -> str:
    if not value:
        return ""
    try:
        return str(make_header(decode_header(value))).strip()
    except (LookupError, UnicodeDecodeError):
        return value.strip()


def normalized_subject(value: str | None) -> str:
    return " ".join(REPLY_PREFIX.sub("", decoded_header(value)).lower().split())


def referenced_message_ids(message) -> list[str]:
    values = " ".join(filter(None, [message.get("In-Reply-To", ""), message.get("References", "")]))
    return list(dict.fromkeys(re.findall(r"<[^<>\s]+>", values)))


def sender_address(message) -> str:
    addresses = getaddresses([decoded_header(message.get("From"))])
    return addresses[0][1].strip().lower() if addresses else ""


def is_automatic(message, sender: str) -> bool:
    auto_submitted = str(message.get("Auto-Submitted", "no")).strip().lower()
    precedence = str(message.get("Precedence", "")).strip().lower()
    local_part = sender.partition("@")[0]
    return (
        auto_submitted not in {"", "no"}
        or precedence in {"bulk", "junk", "list"}
        or local_part in {"mailer-daemon", "postmaster", "noreply", "no-reply"}
    )


def _match_message(conn, references: list[str], sender: str, subject: str):
    if references:
        row = conn.execute(
            """
            SELECT id,lead_id,destination,subject
            FROM outreach.messages
            WHERE provider_message_id = ANY(%s)
            ORDER BY created_at DESC
            LIMIT 1
            """,
            (references,),
        ).fetchone()
        if row:
            return row
    if not sender:
        return None
    candidates = conn.execute(
        """
        SELECT id,lead_id,destination,subject
        FROM outreach.messages
        WHERE lower(destination)=lower(%s)
          AND sent_at >= now() - interval '90 days'
        ORDER BY sent_at DESC
        LIMIT 20
        """,
        (sender,),
    ).fetchall()
    if not candidates:
        return None
    normalized = normalized_subject(subject)
    if normalized:
        for candidate in candidates:
            if normalized_subject(candidate["subject"]) == normalized:
                return candidate
    return candidates[0]


def _event_key(account: str, uid: str, message) -> str:
    inbound_id = str(message.get("Message-ID", "")).strip()
    stable = inbound_id or uid
    digest = hashlib.sha256(f"{account.lower()}|{stable}".encode()).hexdigest()
    return f"imap-reply-{digest}"


def sync_inbox_replies(conn, settings) -> dict:
    if not settings.inbox_sync_enabled:
        return {"enabled": False, "checked": 0, "matched": 0, "ignored": 0}
    settings.validate_inbox()
    client_class = imaplib.IMAP4_SSL if settings.imap_ssl else imaplib.IMAP4
    client = client_class(settings.imap_host, settings.imap_port)
    checked = matched = ignored = 0
    matched_replies: list[dict] = []
    try:
        if not settings.imap_ssl:
            client.starttls()
        client.login(settings.imap_username, settings.imap_password)
        status, _ = client.select(settings.imap_folder, readonly=True)
        if status != "OK":
            raise RuntimeError(f"Não foi possível abrir a pasta {settings.imap_folder}")
        since = (
            datetime.now(timezone.utc) - timedelta(days=settings.inbox_lookback_days)
        ).strftime("%d-%b-%Y")
        status, data = client.uid("search", None, "SINCE", since)
        if status != "OK":
            raise RuntimeError("Não foi possível pesquisar a caixa de entrada")
        uids = (data[0] or b"").split()[-settings.inbox_batch_limit :]
        for uid_bytes in uids:
            uid = uid_bytes.decode("ascii", errors="ignore")
            status, parts = client.uid(
                "fetch",
                uid,
                "(BODY.PEEK[HEADER.FIELDS (AUTO-SUBMITTED FROM IN-REPLY-TO MESSAGE-ID PRECEDENCE REFERENCES SUBJECT)])",
            )
            if status != "OK":
                ignored += 1
                continue
            raw = next(
                (part[1] for part in parts if isinstance(part, tuple) and part[1]),
                None,
            )
            if not raw:
                ignored += 1
                continue
            checked += 1
            message = message_from_bytes(raw, policy=policy.default)
            sender = sender_address(message)
            if is_automatic(message, sender):
                ignored += 1
                continue
            event_key = _event_key(settings.imap_username, uid, message)
            exists = conn.execute(
                "SELECT 1 FROM outreach.events WHERE provider_event_id=%s",
                (event_key,),
            ).fetchone()
            if exists:
                continue
            subject = decoded_header(message.get("Subject"))
            outbound = _match_message(conn, referenced_message_ids(message), sender, subject)
            if not outbound:
                ignored += 1
                continue
            conn.execute(
                """
                INSERT INTO outreach.events
                  (message_id,event_type,provider_event_id,payload,occurred_at)
                VALUES (%s,'replied',%s,jsonb_build_object('source','imap'),now())
                ON CONFLICT (provider_event_id) DO NOTHING
                """,
                (outbound["id"], event_key),
            )
            conn.execute(
                """
                UPDATE outreach.messages
                SET status='replied',replied_at=coalesce(replied_at,now()),updated_at=now()
                WHERE id=%s
                """,
                (outbound["id"],),
            )
            conn.execute(
                "UPDATE outreach.leads SET status='replied',updated_at=now() WHERE id=%s",
                (outbound["lead_id"],),
            )
            matched += 1
            matched_replies.append(
                {"message_id": outbound["id"], "destination": outbound["destination"]}
            )
        conn.commit()
    finally:
        try:
            client.logout()
        except (imaplib.IMAP4.error, OSError):
            pass
    return {
        "enabled": True,
        "checked": checked,
        "matched": matched,
        "ignored": ignored,
        "replies": matched_replies,
    }
