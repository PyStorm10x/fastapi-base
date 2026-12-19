"""OAuth helper для GigaChat API.

Используется GigaChatClient и GigaChatVisionProvider.
"""

import httpx

from config import settings

GIGACHAT_OAUTH_URL = "https://ngw.devices.sberbank.ru:9443/api/v2/oauth"


class GigaChatAuthError(Exception):
    """Ошибка OAuth GigaChat."""

    def __init__(
        self, message: str, status_code: int | None = None
    ) -> None:
        super().__init__(message)
        self.status_code = status_code


class GigaChatUnavailable(Exception):
    """GigaChat недоступен (сеть, 5xx, 429)."""

    def __init__(
        self, message: str, status_code: int | None = None
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.retryable = True


async def get_access_token(
    http_client: httpx.AsyncClient | None = None,
    credentials: str | None = None,
    scope: str | None = None,
    oauth_url: str | None = None,
) -> tuple[str, float]:
    """Получить access token для GigaChat.

    Возвращает (token, expires_in_seconds).
    """
    if credentials is None:
        credentials = settings.gigachat_credentials
    if scope is None:
        scope = settings.gigachat_scope
    if oauth_url is None:
        oauth_url = GIGACHAT_OAUTH_URL

    try:
        if http_client is not None:
            response = await http_client.post(
                oauth_url,
                headers={
                    "Authorization": f"Basic {credentials}",
                    "RqUID": "00000000-0000-0000-0000-000000000000",
                    "Content-Type": "application/x-www-form-urlencoded",
                },
                data={
                    "scope": scope,
                    "grant_type": "client_credentials",
                },
            )
        else:
            async with httpx.AsyncClient(timeout=30.0) as client:
                response = await client.post(
                    oauth_url,
                    headers={
                        "Authorization": f"Basic {credentials}",
                        "RqUID": "00000000-0000-0000-0000-000000000000",
                        "Content-Type": "application/x-www-form-urlencoded",
                    },
                    data={
                        "scope": scope,
                        "grant_type": "client_credentials",
                    },
                )
    except httpx.HTTPError as exc:
        raise GigaChatUnavailable("GigaChat OAuth network error") from exc

    if response.status_code in (401, 403):
        raise GigaChatAuthError(
            "GigaChat OAuth rejected", response.status_code
        )
    if response.status_code >= 500 or response.status_code == 429:
        raise GigaChatUnavailable(
            "GigaChat OAuth unavailable", response.status_code
        )
    if response.status_code >= 400:
        raise GigaChatAuthError(
            "GigaChat OAuth error", response.status_code
        )

    data = response.json()
    token = data.get("access_token")
    if not token:
        raise GigaChatAuthError("GigaChat OAuth returned no token")
    expires_in = float(data.get("expires_in") or 1800)
    # expires_in в миллисекундах у GigaChat
    if expires_in > 100000:
        expires_in = expires_in / 1000
    return token, expires_in
