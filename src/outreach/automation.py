from datetime import datetime

from .config import Settings
from .inbox import sync_inbox_replies
from .operational import (
    maybe_send_daily_report,
    send_dispatch_failure_alert,
    send_operational_notification,
)
from .service import (
    ensure_automated_cadence,
    ensure_automation_schema,
    prepare_cadence_messages,
    sync_leads,
)
from .worker import process_batch


def run_automated_dispatch(conn, settings: Settings, limit: int) -> dict:
    ensure_automation_schema(conn)
    try:
        inbox = sync_inbox_replies(conn, settings)
    except Exception as exc:  # fronteira externa: IMAP não pode interromper os envios
        inbox = {
            "enabled": getattr(settings, "inbox_sync_enabled", False),
            "checked": 0,
            "matched": 0,
            "ignored": 0,
            "error": f"{exc.__class__.__name__}: {str(exc)[:180]}",
        }
        send_operational_notification(
            conn,
            settings,
            notification_type="inbox_sync_failure",
            dedupe_key=f"inbox-sync-failure:{datetime.now():%Y-%m-%d-%H}",
            subject="[MestreLead] Falha ao verificar respostas",
            body=(
                "A leitura automática da caixa de entrada falhou, mas os envios "
                f"continuaram normalmente. Detalhe: {inbox['error']}"
            ),
        )
    if inbox.get("matched"):
        send_operational_notification(
            conn,
            settings,
            notification_type="inbox_replies",
            dedupe_key=f"inbox-replies:{datetime.now():%Y-%m-%d-%H-%M}",
            subject=f"[MestreLead] {inbox['matched']} nova(s) resposta(s)",
            body=(
                f"Foram identificadas {inbox['matched']} nova(s) resposta(s) "
                "na caixa de entrada. A cadência desses contatos foi interrompida."
            ),
        )
    synced = sync_leads(conn)
    prepared = 0
    campaign_id = None
    if settings.automated_cadence_enabled:
        campaign = ensure_automated_cadence(conn, settings)
        campaign_id = campaign["id"]
        prepared = prepare_cadence_messages(conn, campaign_id, settings)

    delivery = process_batch(conn, settings, campaign_id, limit, 0)
    summary = {
        "campaign_id": campaign_id,
        "synced": synced,
        "prepared_cadence": prepared,
        "inbox": inbox,
        **delivery,
    }
    summary["failure_alert"] = send_dispatch_failure_alert(conn, settings, summary)
    summary["daily_report"] = maybe_send_daily_report(conn, settings)
    return summary
