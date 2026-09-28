from .config import Settings
from .operational import maybe_send_daily_report, send_dispatch_failure_alert
from .service import (
    ensure_automated_cadence,
    ensure_automation_schema,
    prepare_cadence_messages,
    sync_leads,
)
from .worker import process_batch


def run_automated_dispatch(conn, settings: Settings, limit: int) -> dict:
    ensure_automation_schema(conn)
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
        **delivery,
    }
    summary["failure_alert"] = send_dispatch_failure_alert(conn, settings, summary)
    summary["daily_report"] = maybe_send_daily_report(conn, settings)
    return summary
