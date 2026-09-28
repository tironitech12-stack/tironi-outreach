from pathlib import Path
from types import SimpleNamespace

from outreach.providers.base import OutboundEmail
from outreach.providers.smtp import build_message
from outreach.service import STORY_TEMPLATE_NAMES, prepare_cadence_messages


class Result:
    def __init__(self, *, row=None, rows=None, rowcount=0):
        self.row = row
        self.rows = rows or []
        self.rowcount = rowcount

    def fetchone(self):
        return self.row

    def fetchall(self):
        return self.rows


class CadenceConnection:
    def __init__(self):
        self.insert_query = ""
        self.insert_params = ()
        self.committed = False

    def execute(self, query, params=None):
        if "cadence_enabled=true" in query and "SELECT *" in query:
            return Result(
                row={
                    "id": 9,
                    "cadence_enabled": True,
                    "cadence_delay_days": 7,
                    "cadence_max_steps": 6,
                }
            )
        if "FROM outreach.templates" in query:
            return Result(
                rows=[
                    {
                        "id": index + 1,
                        "name": name,
                        "subject": f"Assunto {index + 1} {{empresa}}",
                        "text_body": f"Texto {index + 1} {{empresa}}",
                        "html_body": f"<p>Modelo {index + 1} {{empresa}}</p>",
                    }
                    for index, name in enumerate(STORY_TEMPLATE_NAMES)
                ]
            )
        if "INSERT INTO outreach.messages" in query:
            self.insert_query = query
            self.insert_params = params
            return Result(rowcount=3)
        raise AssertionError(query)

    def commit(self):
        self.committed = True


def test_cadence_queues_next_story_model_only_after_previous_delivery():
    conn = CadenceConnection()
    settings = SimpleNamespace(prepared_queue_target=400)

    assert prepare_cadence_messages(conn, 9, settings) == 3
    assert "last_status IN ('sent','delivered')" in conn.insert_query
    assert "lead_quality'='A'" in conn.insert_query
    assert "outreach_eligible" in conn.insert_query
    assert "template_id" in conn.insert_query
    assert "ON CONFLICT" in conn.insert_query
    assert conn.committed is True


def test_cadence_migration_expands_steps_and_adds_notification_log():
    sql = (
        Path(__file__).resolve().parents[1] / "sql" / "010_automated_cadence_notifications.sql"
    ).read_text(encoding="utf-8")

    assert "sequence_step BETWEEN 0 AND 31" in sql
    assert "cadence_enabled" in sql
    assert "operational_notifications" in sql
    assert "template_id" in sql


def test_operational_email_is_not_marked_as_bulk_marketing():
    settings = SimpleNamespace(
        from_name="Tironi Tech",
        from_email="contato@tironitech.com",
        reply_to="tironi@tironitech.com",
    )
    message = build_message(
        settings,
        OutboundEmail(
            message_id=-1,
            to="tironi@tironitech.com",
            subject="Relatório",
            text="Tudo funcionando.",
            unsubscribe_url="",
            transactional=True,
        ),
    )

    assert "List-Unsubscribe" not in message
    assert "Precedence" not in message
    assert "Não deseja mais receber" not in message.get_content()
