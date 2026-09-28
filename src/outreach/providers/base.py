from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class OutboundEmail:
    message_id: int
    to: str
    subject: str
    text: str
    unsubscribe_url: str
    html: str | None = None
    open_tracking_url: str | None = None
    click_tracking_base_url: str | None = None
    transactional: bool = False


@dataclass(frozen=True)
class SendResult:
    accepted: bool
    provider_message_id: str | None = None
    error: str | None = None


class EmailProvider(Protocol):
    def send(self, email: OutboundEmail) -> SendResult: ...
