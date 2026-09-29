from types import SimpleNamespace

from outreach import cli
from outreach import worker
from outreach.campaign import (
    BODY_TEMPLATE,
    FOLLOW_UP_BODY_TEMPLATE,
    FOLLOW_UP_SUBJECT_TEMPLATE,
    HTML_TEMPLATE,
    SUBJECT_TEMPLATE,
)
from outreach.providers.base import OutboundEmail
from outreach.providers.smtp import build_message
from outreach.reputation import (
    ReputationSnapshot,
    normalize_sendpulse_event,
    permanent_suppression_reason,
    reputation_pause_reasons,
)
from outreach.security import (
    tracking_token,
    unsubscribe_token,
    valid_tracking_token,
    valid_unsubscribe_token,
)
from outreach.service import (
    contact_role,
    inside_send_window,
    normalize_email,
    prepare_campaign,
    prepare_followups,
    render,
    sync_leads,
)


def test_24_hour_mode_ignores_legacy_business_hours():
    settings = SimpleNamespace(
        send_24_hours=True,
        send_start_hour=9,
        send_end_hour=17,
        timezone="America/Sao_Paulo",
    )

    assert inside_send_window(settings)


def test_email_normalization():
    assert normalize_email("Contato <Contato@Empresa.com.br>") == "contato@empresa.com.br"
    assert normalize_email("inválido") is None


def test_contact_roles():
    assert contact_role("vendas@empresa.com.br") == "sales"
    assert contact_role("fiscal@empresa.com.br") == "finance"
    assert contact_role("canal.fiscal@empresa.com.br") == "finance"
    assert contact_role("contasapagar@empresa.com.br") == "finance"
    assert contact_role("pessoa@escritoriocontabil.com.br") == "finance"


class SyncLeadsConnection:
    def __init__(self):
        self.committed = False
        self.source_query = ""

    def execute(self, query, params=None):
        if "to_regclass('cnpj.prospectos_qualificados')" in query:
            return FakeResult(row={"prospects": "cnpj.prospectos_qualificados"})
        if "INSERT INTO outreach.leads" in query:
            self.source_query = query
            return FakeResult(rowcount=1)
        if "to_regclass('outreach.lead_metrics')" in query:
            return FakeResult(row={"available": False})
        raise AssertionError(query)

    def commit(self):
        self.committed = True


def test_sync_leads_uses_only_proven_quality_a_source():
    conn = SyncLeadsConnection()

    assert sync_leads(conn) == 1
    assert conn.committed
    assert "qualification_status = 'qualified'" in conn.source_query
    assert "p.lead_quality='A'" in conn.source_query
    assert "intelligence.email_verifications" in conn.source_query
    assert "d.site_valid IS TRUE" in conn.source_query
    assert "'outreach_eligible',true" in conn.source_query
    assert "whatsapp_url" in conn.source_query
    assert "jsonb_strip_nulls(jsonb_build_object" in conn.source_query
    assert "to_jsonb(p)" not in conn.source_query


def test_render():
    assert render("Olá, {empresa}", {"trade_name": "Loja X"}) == "Olá, Loja X"
    assert "Loja X" in render(SUBJECT_TEMPLATE, {"trade_name": "Loja X"})
    assert "Olá, equipe da Loja X" in render(BODY_TEMPLATE, {"trade_name": "Loja X"})
    html = render(HTML_TEMPLATE, {"trade_name": "Loja X"})
    assert "Olá, equipe da Loja X" in html
    assert "{unsubscribe_url}" in html
    assert "@media" in html


def test_html_email_has_text_fallback_and_unsubscribe_headers():
    settings = SimpleNamespace(
        from_name="Tironi Tech",
        from_email="tironi@tironitech.com",
        reply_to="tironi@tironitech.com",
    )
    email = OutboundEmail(
        message_id=42,
        to="contato@empresa.com.br",
        subject="Uma ideia para a Empresa",
        text="Olá, Empresa.",
        unsubscribe_url="https://example.com/unsubscribe/42",
        html='<p>Olá.</p><a href="{unsubscribe_url}">Descadastrar</a>',
    )

    message = build_message(settings, email)

    assert message.get_content_type() == "multipart/alternative"
    assert message["Precedence"] == "bulk"
    assert message["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"
    assert (
        "https://example.com/unsubscribe/42"
        in message.get_body(preferencelist=("html",)).get_content()
    )


def test_html_email_adds_first_party_open_and_click_tracking():
    settings = SimpleNamespace(
        from_name="Tironi Tech",
        from_email="tironi@tironitech.com",
        reply_to="tironi@tironitech.com",
    )
    email = OutboundEmail(
        message_id=42,
        to="contato@empresa.com.br",
        subject="Uma ideia",
        text="Olá.",
        unsubscribe_url="https://example.com/unsubscribe/42",
        html=(
            '<html><body><a href="https://tironitech.com/servicos">Conhecer</a>'
            '<a href="{unsubscribe_url}">Descadastrar</a></body></html>'
        ),
        open_tracking_url="https://api.example.com/t/o/42.gif?token=open",
        click_tracking_base_url="https://api.example.com/t/c/42?token=click",
    )

    html = build_message(settings, email).get_body(preferencelist=("html",)).get_content()

    assert "api.example.com/t/c/42?token=click&url=" in html
    assert "tironitech.com%2Fservicos" in html
    assert 'href="https://example.com/unsubscribe/42"' in html
    assert 'src="https://api.example.com/t/o/42.gif?token=open"' in html


def test_unsubscribe_signature():
    token = unsubscribe_token(42, "a@b.com", "secret")
    assert valid_unsubscribe_token(42, "a@b.com", token, "secret")
    assert not valid_unsubscribe_token(43, "a@b.com", token, "secret")


def test_tracking_signature_is_bound_to_message_destination_and_event():
    token = tracking_token(42, "a@b.com", "open", "secret")
    assert valid_tracking_token(42, "a@b.com", "open", token, "secret")
    assert not valid_tracking_token(42, "a@b.com", "click", token, "secret")
    assert not valid_tracking_token(42, "outro@b.com", "open", token, "secret")


def test_sendpulse_event_names_are_normalized_and_suppressed_safely():
    assert normalize_sendpulse_event("hard_bounces") == "hard_bounce"
    assert normalize_sendpulse_event("soft_bounces") == "soft_bounce"
    assert normalize_sendpulse_event("spam_by_user") == "spam"
    assert normalize_sendpulse_event("unsubscribed") == "unsubscribed"
    assert permanent_suppression_reason("hard_bounce") == "invalid_address"
    assert permanent_suppression_reason("soft_bounce") is None
    assert permanent_suppression_reason("spam") == "spam_complaint"


def test_reputation_limits_pause_before_sendpulse_limits():
    snapshot = ReputationSnapshot(
        sent_15m=100,
        bounced_15m=5,
        sent_24h=500,
        complaints_24h=1,
    )
    assert reputation_pause_reasons(
        snapshot,
        minimum_sample=20,
        max_bounce_rate_percent=5,
        max_complaint_rate_percent=0.2,
    ) == ["bounce_rate", "complaint_rate"]


def test_reputation_limits_ignore_tiny_samples():
    snapshot = ReputationSnapshot(1, 1, 1, 1)
    assert not reputation_pause_reasons(
        snapshot,
        minimum_sample=20,
        max_bounce_rate_percent=5,
        max_complaint_rate_percent=0.2,
    )


class FakeResult:
    def __init__(self, *, row=None, rows=None, rowcount=0):
        self.row = row
        self.rows = rows or []
        self.rowcount = rowcount

    def fetchone(self):
        return self.row

    def fetchall(self):
        return self.rows


class PrepareCampaignConnection:
    def __init__(self):
        self.insert_count = 0
        self.selection_query = ""

    def execute(self, query, params=None):
        if "SELECT * FROM outreach.campaigns" in query:
            return FakeResult(
                row={
                    "id": 7,
                    "channel": "email",
                    "subject_template": SUBJECT_TEMPLATE,
                    "body_template": BODY_TEMPLATE,
                }
            )
        if "SELECT l.* FROM outreach.leads" in query:
            return FakeResult(
                rows=[
                    {
                        "id": 11,
                        "email": "contato@empresa.com.br",
                        "email_domain": "empresa.com.br",
                        "company_name": "Empresa",
                        "trade_name": "Loja X",
                    }
                ]
            )
        if "INSERT INTO outreach.messages" in query:
            self.selection_query = query
            self.insert_count += 1
            return FakeResult(rowcount=1 if self.insert_count == 1 else 0)
        raise AssertionError(query)

    def commit(self):
        pass


def test_prepare_campaign_counts_only_new_messages():
    conn = PrepareCampaignConnection()
    settings = SimpleNamespace(require_approval=False)

    assert prepare_campaign(conn, 7, settings) == 1
    assert prepare_campaign(conn, 7, settings) == 0
    assert "WHEN 'A' THEN 0" in conn.selection_query
    assert "l.lead_score DESC NULLS LAST" in conn.selection_query
    assert "outreach_eligible" in conn.selection_query
    assert "PREPARED_QUEUE_TARGET" not in conn.selection_query


class PrepareFollowupConnection:
    def __init__(self):
        self.insert_count = 0
        self.selection_params = None
        self.selection_query = None

    def execute(self, query, params=None):
        if "JOIN outreach.messages initial" in query:
            self.selection_query = query
            self.selection_params = params
            return FakeResult(
                rows=[
                    {
                        "id": 11,
                        "email": "contato@empresa.com.br",
                        "email_domain": "empresa.com.br",
                        "company_name": "Empresa",
                        "trade_name": "Loja X",
                    }
                ]
            )
        if "INSERT INTO outreach.messages" in query:
            self.insert_count += 1
            return FakeResult(rowcount=1 if self.insert_count == 1 else 0)
        raise AssertionError(query)

    def commit(self):
        pass


def test_followup_uses_delay_and_is_not_duplicated():
    conn = PrepareFollowupConnection()

    first = prepare_followups(
        conn,
        7,
        FOLLOW_UP_SUBJECT_TEMPLATE,
        FOLLOW_UP_BODY_TEMPLATE,
        delay_days=7,
    )
    second = prepare_followups(
        conn,
        7,
        FOLLOW_UP_SUBJECT_TEMPLATE,
        FOLLOW_UP_BODY_TEMPLATE,
        delay_days=7,
    )

    assert first == 1
    assert second == 0
    assert conn.selection_params == (7, 7)
    assert "l.status='contacted'" in conn.selection_query


def test_batch_respects_limit_and_stops_after_failure(monkeypatch):
    sent_totals = iter([10, 11])
    statuses = iter(["sent", "failed", "sent"])
    monkeypatch.setattr(worker, "sent_today", lambda conn, settings: next(sent_totals))
    monkeypatch.setattr(
        worker,
        "process_one_result",
        lambda conn, settings, campaign_id: next(statuses),
    )
    monkeypatch.setattr(worker, "queued_for_campaign", lambda conn, campaign_id: 20)
    monkeypatch.setattr(worker.time, "sleep", lambda seconds: None)
    settings = SimpleNamespace(daily_limit=300)

    result = worker.process_batch(object(), settings, 7, limit=300, interval_seconds=30)

    assert result["processed"] == 2
    assert result["sent"] == 1
    assert result["failed"] == 1
    assert result["remaining_daily"] == 289


def test_batch_never_exceeds_remaining_daily_limit(monkeypatch):
    sent_totals = iter([299, 300])
    monkeypatch.setattr(worker, "sent_today", lambda conn, settings: next(sent_totals))
    monkeypatch.setattr(
        worker,
        "process_one_result",
        lambda conn, settings, campaign_id: "sent",
    )
    monkeypatch.setattr(worker, "queued_for_campaign", lambda conn, campaign_id: 20)
    settings = SimpleNamespace(daily_limit=300)

    result = worker.process_batch(object(), settings, 7, limit=300, interval_seconds=0)

    assert result["processed"] == 1
    assert result["remaining_daily"] == 0


class DryRunDatabase:
    class Connection:
        def __init__(self):
            self.rolled_back = False

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, traceback):
            return False

        def rollback(self):
            self.rolled_back = True

    def __init__(self):
        self.connection = self.Connection()

    def connect(self):
        return self.connection


def test_daily_dry_run_does_not_sync_or_prepare(monkeypatch):
    monkeypatch.setattr(cli, "active_scheduled_campaigns", lambda conn: [])
    monkeypatch.setattr(
        cli,
        "sync_leads",
        lambda conn, commit: 12 if commit is False else None,
    )
    monkeypatch.setattr(
        cli,
        "ensure_campaign",
        lambda *args, commit, **kwargs: {"id": 7} if commit is False else None,
    )
    monkeypatch.setattr(
        cli,
        "prepare_campaign",
        lambda conn, campaign_id, settings, commit: 10 if commit is False else None,
    )
    monkeypatch.setattr(
        cli,
        "prepare_followups",
        lambda *args, commit: 2 if commit is False else None,
    )
    monkeypatch.setattr(cli, "queued_for_campaign", lambda conn, campaign_id: 15)
    monkeypatch.setattr(cli, "sent_today", lambda conn, settings: 5)
    settings = SimpleNamespace(
        dry_run=True,
        daily_limit=300,
        followup_delay_days=7,
        max_followups=1,
    )
    db = DryRunDatabase()

    result = cli.run_daily(settings, db, limit=1, interval_seconds=0)

    assert result["would_send"] == 1
    assert result["processed"] == 0
    assert result["synced"] == 12
    assert db.connection.rolled_back


def test_dispatch_prefers_active_user_campaigns(monkeypatch):
    campaigns = [{"id": 17, "name": "Campanha selecionada"}]
    monkeypatch.setattr(cli, "active_scheduled_campaigns", lambda conn: campaigns)
    monkeypatch.setattr(
        cli,
        "ensure_campaign",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("não deve criar campanha automática")
        ),
    )

    assert cli.campaigns_for_dispatch(object(), SimpleNamespace(), commit=True) == campaigns


def test_daily_run_blocks_on_uncertain_delivery(monkeypatch):
    monkeypatch.setattr(cli, "recover_stale_sending", lambda conn: 1)
    monkeypatch.setattr(cli, "uncertain_delivery_count", lambda conn: 1)
    monkeypatch.setattr(cli, "sent_today", lambda conn, settings: 1)
    monkeypatch.setattr(
        cli,
        "sync_leads",
        lambda conn: (_ for _ in ()).throw(
            AssertionError("não deve sincronizar com entrega incerta")
        ),
    )
    settings = SimpleNamespace(dry_run=False, daily_limit=300)

    result = cli.run_daily(settings, DryRunDatabase(), limit=300, interval_seconds=30)

    assert result["delivery_uncertain"] == 1
    assert result["processed"] == 0
