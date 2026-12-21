import httpx

from config import settings

# Размер чанка при стриминге медиа из MAX.
_CHUNK_SIZE = 256 * 1024


class MaxAPIError(Exception):
    """Базовая ошибка обращения к MAX API."""

    def __init__(
        self,
        message: str,
        status_code: int | None = None,
        retryable: bool = False,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.retryable = retryable


class MaxAuthError(MaxAPIError):
    """Токен бота отклонён MAX (401/403)."""


class MaxAPIUnavailable(MaxAPIError):
    """MAX API недоступен: таймаут, сеть, 5xx, 429."""


class MaxFileTooLarge(MaxAPIError):
    """Файл в MAX превышает лимит; чтение прервано на лимите."""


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
        except httpx.TimeoutException as exc:
            # Таймаут/обрыв соединения — транзиентно.
            raise MaxAPIUnavailable("MAX API timed out", retryable=True) from exc
        except httpx.HTTPError as exc:
            raise MaxAPIUnavailable("MAX API is unavailable", retryable=True) from exc

        if response.status_code in (401, 403):
            raise MaxAuthError(
                "MAX rejected bot token", status_code=response.status_code
            )
        if response.status_code >= 500 or response.status_code == 429:
            # 5xx и 429 — транзиентны, имеет смысл повторить.
            raise MaxAPIUnavailable(
                f"MAX API returned {response.status_code}",
                status_code=response.status_code,
                retryable=True,
            )
        if response.status_code >= 400:
            raise MaxAPIError(
                f"MAX API returned {response.status_code}",
                status_code=response.status_code,
            )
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

    async def send_message(self, bot_token: str, chat_id: str, text: str) -> dict:
        # MAX различает личный диалог (user_id) и чат (chat_id).
        # Положительный числовой id — личный диалог; всё остальное
        # (в т.ч. отрицательный id группового чата) — чат.
        # Previously нечисловые id уходили вообще без адресата,
        # и ответ в групповой чат молча не доходил.
        if str(chat_id).isdigit() and int(chat_id) > 0:
            params = {"user_id": chat_id}
        else:
            params = {"chat_id": chat_id}
        response = await self._request(
            "POST",
            "/messages",
            headers=self._auth_headers(bot_token),
            params=params,
            json={"text": text},
        )
        return response.json()

    async def get_file(
        self, bot_token: str, file_id: str, max_bytes: int | None = None
    ) -> bytes:
        """Скачивает медиа из MAX.

        При заданном max_bytes читает поток чанками и прерывает чтение
        на лимите, а не грузит файл целиком в память (лимит приходит
        от MAX не всегда, поэтому проверяется на стороне клиента).
        """
        async with self._http.stream(
            "GET",
            f"{self._base_url}/files/{file_id}",
            headers=self._auth_headers(bot_token),
        ) as response:
            status = response.status_code
            if status in (401, 403):
                raise MaxAuthError("MAX rejected bot token", status_code=status)
            if status >= 500 or status == 429:
                raise MaxAPIUnavailable(
                    f"MAX API returned {status}",
                    status_code=status,
                    retryable=True,
                )
            if status >= 400:
                raise MaxAPIError(f"MAX API returned {status}", status_code=status)

            chunks: list[bytes] = []
            total = 0
            async for chunk in response.aiter_bytes(_CHUNK_SIZE):
                total += len(chunk)
                if max_bytes is not None and total > max_bytes:
                    raise MaxFileTooLarge(
                        f"file exceeds {max_bytes} bytes",
                        status_code=status,
                    )
                chunks.append(chunk)
            return b"".join(chunks)


def get_max_client(request) -> MaxClient:
    """FastAPI-зависимость: клиент MAX с общим httpx-клиентом из lifespan."""
    return MaxClient(http_client=request.app.state.http_client)
