from email import message_from_string, policy
from types import SimpleNamespace

import pytest

from outreach.config import Settings
from outreach.inbox import (
    is_automatic,
    normalized_subject,
    referenced_message_ids,
    sender_address,
    sync_inbox_replies,
)


def parsed(raw: str):
    return message_from_string(raw, policy=policy.default)


def test_reply_headers_are_normalized_and_linked_to_original_message():
    message = parsed(
        "From: Cliente <cliente@empresa.com>\n"
        "Subject: Re: Empresa: quando tudo depende de você\n"
        "In-Reply-To: <original@tironitech.com>\n"
        "References: <older@tironitech.com> <original@tironitech.com>\n\n"
    )

    assert sender_address(message) == "cliente@empresa.com"
    assert normalized_subject(message["Subject"]) == "empresa: quando tudo depende de você"
    assert referenced_message_ids(message) == [
        "<original@tironitech.com>",
        "<older@tironitech.com>",
    ]


def test_automatic_and_bulk_messages_are_not_treated_as_replies():
    automatic = parsed(
        "From: Mailer-Daemon <mailer-daemon@empresa.com>\nAuto-Submitted: auto-generated\n\n"
    )
    bulk = parsed("From: news@empresa.com\nPrecedence: bulk\n\n")

    assert is_automatic(automatic, sender_address(automatic)) is True
    assert is_automatic(bulk, sender_address(bulk)) is True


def test_disabled_inbox_does_not_open_external_connection():
    result = sync_inbox_replies(object(), SimpleNamespace(inbox_sync_enabled=False))

    assert result == {"enabled": False, "checked": 0, "matched": 0, "ignored": 0}


def test_enabled_inbox_requires_connection_settings():
    settings = Settings(
        inbox_sync_enabled=True,
        imap_host="",
        imap_username="",
        imap_password="",
    )

    with pytest.raises(RuntimeError, match="IMAP_HOST"):
        settings.validate_inbox()
