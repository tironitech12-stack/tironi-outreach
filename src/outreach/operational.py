from datetime import datetime
from zoneinfo import ZoneInfo

from .config import Settings
from .providers.base import OutboundEmail
from .providers.smtp import SmtpProvider


def send_operational_notification(
    conn,
    settings: Settings,
    *,
    notification_type: str,
    dedupe_key: str,
    subject: str,
    body: str,
) -> dict:
    if not settings.operations_email:
        return {"status": "disabled"}
    row = conn.execute(
        """
        INSERT INTO outreach.operational_notifications
          (notification_type,dedupe_key,destination,subject,body_text)
        VALUES (%s,%s,%s,%s,%s)
        ON CONFLICT (dedupe_key) DO UPDATE SET
          status='pending',attempt_count=outreach.operational_notifications.attempt_count,
          subject=EXCLUDED.subject,body_text=EXCLUDED.body_text,updated_at=now()
        WHERE outreach.operational_notifications.status='failed'
          AND outreach.operational_notifications.updated_at < now()-interval '1 hour'
        RETURNING id,status
        """,
        (notification_type, dedupe_key, settings.operations_email, subject, body),
    ).fetchone()
    if not row:
        return {"status": "already_recorded"}

    result = SmtpProvider(settings).send(
        OutboundEmail(
            message_id=-int(row["id"]),
            to=settings.operations_email,
            subject=subject,
            text=body,
            unsubscribe_url="",
            transactional=True,
        )
    )
    if result.accepted:
        conn.execute(
            """
            UPDATE outreach.operational_notifications
            SET status='sent',attempt_count=attempt_count+1,
                provider_message_id=%s,last_error=NULL,sent_at=now(),updated_at=now()
            WHERE id=%s
            """,
            (result.provider_message_id, row["id"]),
        )
        status = "sent"
    else:
        conn.execute(
            """
            UPDATE outreach.operational_notifications
            SET status='failed',attempt_count=attempt_count+1,last_error=%s,updated_at=now()
            WHERE id=%s
            """,
            (result.error, row["id"]),
        )
        status = "failed"
    conn.commit()
    return {"status": status, "error": result.error}


def maybe_send_daily_report(conn, settings: Settings) -> dict:
    local_now = datetime.now(ZoneInfo(settings.timezone))
    if local_now.hour < settings.operations_report_hour:
        return {"status": "not_due"}
    day_start = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
    metrics = conn.execute(
        """
        SELECT
          count(*) FILTER (WHERE m.sent_at >= %s) AS sent,
          count(*) FILTER (WHERE m.delivered_at >= %s) AS delivered,
          count(*) FILTER (WHERE m.status='bounced' AND m.updated_at >= %s) AS bounced,
          count(*) FILTER (WHERE m.replied_at >= %s) AS replied,
          count(*) FILTER (
            WHERE m.status='unsubscribed' AND m.updated_at >= %s
          ) AS unsubscribed,
          count(*) FILTER (
            WHERE m.status IN ('approved','queued','sending','delivery_uncertain')
          ) AS queued,
          count(DISTINCT m.id) FILTER (
            WHERE m.sent_at >= %s AND EXISTS (
              SELECT 1 FROM outreach.events event
              WHERE event.message_id=m.id AND event.event_type IN ('open','opened')
            )
          ) AS opened,
          count(DISTINCT m.id) FILTER (
            WHERE m.sent_at >= %s AND EXISTS (
              SELECT 1 FROM outreach.events event
              WHERE event.message_id=m.id AND event.event_type IN ('click','clicked')
            )
          ) AS clicked,
          (SELECT count(*) FROM outreach.leads lead
           WHERE COALESCE((lead.source_payload->>'outreach_eligible')::boolean,false)
             AND lead.source_payload->>'lead_quality'='A'
             AND lead.status IN ('ready','contacted')) AS eligible_leads
        FROM outreach.messages m
        """,
        (day_start,) * 7,
    ).fetchone()
    steps = conn.execute(
        """
        SELECT m.sequence_step,count(*) FILTER (WHERE m.sent_at IS NOT NULL) AS sent
        FROM outreach.messages m
        JOIN outreach.campaigns campaign ON campaign.id=m.campaign_id
        WHERE campaign.campaign_key='tironi-story-cadence-v1'
        GROUP BY m.sequence_step
        ORDER BY m.sequence_step
        """
    ).fetchall()

    sent = int(metrics["sent"] or 0)
    opened = int(metrics["opened"] or 0)
    clicked = int(metrics["clicked"] or 0)
    replied = int(metrics["replied"] or 0)

    def rate(value: int) -> str:
        return f"{(100 * value / sent):.1f}%" if sent else "0.0%"

    step_lines = (
        "\n".join(
            f"- Modelo {int(row['sequence_step']) + 1}: {int(row['sent'] or 0)} enviados"
            for row in steps
        )
        or "- Nenhuma etapa enviada ainda"
    )
    body = f"""Relatório automático Tironi Tech — {local_now:%d/%m/%Y}

Andamento de hoje:
- Enviados: {sent}
- Entregues confirmados: {int(metrics["delivered"] or 0)}
- Aberturas: {opened} ({rate(opened)})
- Cliques: {clicked} ({rate(clicked)})
- Respostas: {replied} ({rate(replied)})
- Bounces/falhas permanentes: {int(metrics["bounced"] or 0)}
- Descadastros: {int(metrics["unsubscribed"] or 0)}
- Mensagens aguardando: {int(metrics["queued"] or 0)}
- Leads A elegíveis ativos: {int(metrics["eligible_leads"] or 0)}

Cadência acumulada:
{step_lines}

Os envios param automaticamente para quem responder, cancelar ou apresentar falha permanente.
"""
    result = send_operational_notification(
        conn,
        settings,
        notification_type="daily_report",
        dedupe_key=f"daily-report:{local_now:%Y-%m-%d}",
        subject=f"[MestreLead] Relatório diário — {local_now:%d/%m/%Y}",
        body=body,
    )
    conn.execute(
        "DELETE FROM outreach.operational_notifications WHERE created_at < now()-interval '180 days'"
    )
    conn.commit()
    return result


def send_dispatch_failure_alert(conn, settings: Settings, summary: dict) -> dict:
    failed = int(summary.get("failed") or 0)
    uncertain = int(summary.get("delivery_uncertain") or 0)
    if not failed and not uncertain:
        return {"status": "not_needed"}
    local_now = datetime.now(ZoneInfo(settings.timezone))
    body = f"""Alerta automático do MestreLead.

- Falhas no lote: {failed}
- Entregas incertas: {uncertain}
- Processadas: {int(summary.get("processed") or 0)}
- Enviadas: {int(summary.get("sent") or 0)}
- Ainda na fila: {int(summary.get("queued") or 0)}

O lote foi interrompido preventivamente. Verifique a Fila de envio e a SendPulse antes de retomar.
"""
    return send_operational_notification(
        conn,
        settings,
        notification_type="dispatch_failure",
        dedupe_key=f"dispatch-failure:{local_now:%Y-%m-%d-%H}",
        subject="[MestreLead] Atenção: falha no envio automático",
        body=body,
    )
