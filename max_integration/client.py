import httpx

from config import settings


class MaxAPIError(Exception):
    """Базовая ошибка обращения к MAX API."""


class MaxAuthError(MaxAPIError):
    """Токен бота отклонён MAX (401/403)."""


class MaxAPIUnavailable(MaxAPIError):
    """MAX API недоступен: таймаут, сеть, 5xx."""


class MaxClient:
    def __init__(
        self,
        http_client: httpx.AsyncClient,
        base_url: str | None = None,
    ) -> None:
        self._http = http_client
        self._base_url = (base_url or settings.max_api_base_url).rstrip("/")

    async def _request(self, method: str, path: str, **kwargs) -> httpx.Response:
        try:
            response = await self._http.request(
                method, f"{self._base_url}{path}", **kwargs
            )
        except httpx.HTTPError as exc:
            raise MaxAPIUnavailable("MAX API is unavailable") from exc

        if response.status_code in (401, 403):
            raise MaxAuthError("MAX rejected bot token")
        if response.status_code >= 500:
            raise MaxAPIUnavailable(
                f"MAX API returned {response.status_code}"
            )
        if response.status_code >= 400:
            raise MaxAPIError(f"MAX API returned {response.status_code}")
        return response

    @staticmethod
    def _auth_headers(bot_token: str) -> dict[str, str]:
        # Актуальный MAX API требует Authorization-заголовок,
        # query-параметр access_token больше не поддерживается.
        return {"Authorization": bot_token}

    async def get_me(self, bot_token: str) -> dict:
        response = await self._request(
            "GET", "/me", headers=self._auth_headers(bot_token)
        )
        return response.json()

    async def set_webhook(self, bot_token: str, url: str, secret: str) -> bool:
        await self._request(
            "POST",
            "/subscriptions",
            headers=self._auth_headers(bot_token),
            json={"url": url, "secret": secret},
        )
        return True

    async def delete_webhook(self, bot_token: str) -> bool:
        await self._request(
            "DELETE",
            "/subscriptions",
            headers=self._auth_headers(bot_token),
        )
        return True

    async def send_message(
        self, bot_token: str, chat_id: str, text: str
    ) -> dict:
        params = {"user_id": chat_id} if str(chat_id).isdigit() else None
        response = await self._request(
            "POST",
            "/messages",
            headers=self._auth_headers(bot_token),
            params=params,
            json={"text": text},
        )
        return response.json()

    async def get_file(self, bot_token: str, file_id: str) -> bytes:
        response = await self._request(
            "GET",
            f"/files/{file_id}",
            headers=self._auth_headers(bot_token),
        )
        return response.content


def get_max_client(request) -> MaxClient:
    """FastAPI-зависимость: клиент MAX с общим httpx-клиентом из lifespan."""
    return MaxClient(http_client=request.app.state.http_client)
