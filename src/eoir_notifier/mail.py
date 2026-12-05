from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import httpx2

    from eoir_notifier.settings import Settings

MAILGUN_BASE_URL = "https://api.mailgun.net"


async def send_email(
    http: httpx2.AsyncClient,
    *,
    settings: Settings,
    subject: str,
    html: str,
    text: str,
    recipient: str,
) -> None:
    response = await http.post(
        f"{MAILGUN_BASE_URL}/v3/{settings.mailgun_domain}/messages",
        auth=("api", settings.mailgun_api_key),
        data={
            "from": settings.email_from_address,
            "to": [recipient],
            "subject": subject,
            "html": html,
            "text": text,
        },
    )
    response.raise_for_status()
