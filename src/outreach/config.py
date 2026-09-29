from dataclasses import dataclass
import os

from dotenv import load_dotenv

load_dotenv()


def flag(name: str, default: str = "false") -> bool:
    return os.getenv(name, default).lower() in {"1", "true", "yes", "on"}


def deployed_base_url() -> str:
    explicit = os.getenv("PUBLIC_BASE_URL", "").strip()
    if explicit:
        return explicit.rstrip("/")
    vercel_host = os.getenv("VERCEL_PROJECT_PRODUCTION_URL", "").strip()
    if vercel_host:
        return f"https://{vercel_host}".rstrip("/")
    return "http://localhost:8000"


@dataclass(frozen=True)
class Settings:
    database_url: str = os.getenv("DATABASE_URL", "postgresql://cnpj:cnpj@localhost:5432/cnpj")
    email_provider: str = os.getenv("EMAIL_PROVIDER", "sendpulse_smtp")
    smtp_host: str = os.getenv("SMTP_HOST", "smtp-pulse.com")
    smtp_port: int = int(os.getenv("SMTP_PORT", "587"))
    smtp_username: str = os.getenv("SMTP_USERNAME", "")
    smtp_password: str = os.getenv("SMTP_PASSWORD", "")
    smtp_starttls: bool = flag("SMTP_STARTTLS", "true")
    smtp_ssl: bool = flag("SMTP_SSL", "false")
    smtp_timeout: int = int(os.getenv("SMTP_TIMEOUT_SECONDS", "30"))
    from_email: str = os.getenv("OUTREACH_FROM_EMAIL", "")
    from_name: str = os.getenv("OUTREACH_FROM_NAME", "Paulo | Tironi Tech")
    reply_to: str = os.getenv("OUTREACH_REPLY_TO", "")
    public_base_url: str = deployed_base_url()
    unsubscribe_secret: str = os.getenv("UNSUBSCRIBE_SECRET", "")
    api_key: str = os.getenv("API_KEY", "")
    cron_secret: str = os.getenv("CRON_SECRET") or os.getenv("UNSUBSCRIBE_SECRET", "")
    cron_secret_sha256: str = os.getenv(
        "CRON_SECRET_SHA256",
        "420aa8eecfb883d88e5c76d7171d53dae40caec1004051394ffdd8fc8b7bc31f",
    )
    sendpulse_webhook_secret: str = os.getenv("SENDPULSE_WEBHOOK_SECRET", "")
    inbox_sync_enabled: bool = flag("INBOX_SYNC_ENABLED", "false")
    imap_host: str = os.getenv("IMAP_HOST", "")
    imap_port: int = int(os.getenv("IMAP_PORT", "993"))
    imap_username: str = os.getenv("IMAP_USERNAME", "")
    imap_password: str = os.getenv("IMAP_PASSWORD", "")
    imap_folder: str = os.getenv("IMAP_FOLDER", "INBOX")
    imap_ssl: bool = flag("IMAP_SSL", "true")
    inbox_lookback_days: int = int(os.getenv("INBOX_LOOKBACK_DAYS", "30"))
    inbox_batch_limit: int = int(os.getenv("INBOX_BATCH_LIMIT", "200"))
    require_approval: bool = flag("REQUIRE_MANUAL_APPROVAL", "true")
    daily_limit: int = int(os.getenv("DAILY_EMAIL_LIMIT", "400"))
    hourly_limit: int = int(os.getenv("HOURLY_EMAIL_LIMIT", "50"))
    domain_daily_limit: int = int(os.getenv("MAX_PER_DOMAIN_PER_DAY", "2"))
    send_24_hours: bool = flag("SEND_24_HOURS", "true")
    send_start_hour: int = int(os.getenv("SEND_START_HOUR", "0"))
    send_end_hour: int = int(os.getenv("SEND_END_HOUR", "24"))
    timezone: str = os.getenv("APP_TIMEZONE", "America/Sao_Paulo")
    poll_seconds: int = int(os.getenv("WORKER_POLL_SECONDS", "15"))
    max_followups: int = int(os.getenv("MAX_FOLLOW_UPS", "1"))
    followup_delay_days: int = int(os.getenv("FOLLOW_UP_DELAY_DAYS", "7"))
    send_interval_seconds: int = int(os.getenv("SEND_INTERVAL_SECONDS", "72"))
    prepared_queue_target: int = int(os.getenv("PREPARED_QUEUE_TARGET", "400"))
    automated_cadence_enabled: bool = flag("AUTOMATED_CADENCE_ENABLED", "true")
    cadence_delay_days: int = int(os.getenv("CADENCE_DELAY_DAYS", "7"))
    cadence_max_steps: int = int(os.getenv("CADENCE_MAX_STEPS", "6"))
    operations_email: str = os.getenv("OPERATIONS_EMAIL", "tironi@tironitech.com")
    operations_report_hour: int = int(os.getenv("OPERATIONS_REPORT_HOUR", "17"))
    reputation_min_sample: int = int(os.getenv("REPUTATION_MIN_SAMPLE", "20"))
    max_bounce_rate_percent: float = float(os.getenv("MAX_BOUNCE_RATE_PERCENT", "5"))
    max_complaint_rate_percent: float = float(os.getenv("MAX_COMPLAINT_RATE_PERCENT", "0.2"))
    dry_run: bool = flag("DRY_RUN", "true")

    def validate_smtp(self) -> None:
        if self.smtp_ssl and self.smtp_starttls:
            raise RuntimeError("Use SMTP_SSL ou SMTP_STARTTLS, não os dois")
        missing = [
            name
            for name, value in {
                "SMTP_USERNAME": self.smtp_username,
                "SMTP_PASSWORD": self.smtp_password,
                "OUTREACH_FROM_EMAIL": self.from_email,
                "UNSUBSCRIBE_SECRET": self.unsubscribe_secret,
            }.items()
            if not value
        ]
        if missing:
            raise RuntimeError("Configuração ausente: " + ", ".join(missing))

    def validate_inbox(self) -> None:
        if not self.inbox_sync_enabled:
            return
        missing = [
            name
            for name, value in {
                "IMAP_HOST": self.imap_host,
                "IMAP_USERNAME": self.imap_username,
                "IMAP_PASSWORD": self.imap_password,
            }.items()
            if not value
        ]
        if missing:
            raise RuntimeError("Configuração ausente: " + ", ".join(missing))
