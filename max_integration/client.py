import httpx
from fastapi import Request

from config import settings

# Размер чанка при стриминге медиа из MAX.
_CHUNK_SIZE = 256 * 1024

# События для личного бота (webhook /webhooks/max/{user_id}).
_WEBHOOK_UPDATE_TYPES = ["message_created"]

# События для общего бота портала (webhook /webhooks/max): сообщения,
# запуск бота и нажатия inline-кнопок.
GLOBAL_WEBHOOK_UPDATE_TYPES = [
    "message_created",
    "bot_started",
    "message_callback",
]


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
        # POST/DELETE /subscriptions и ещё часть методов могут вернуть
        # HTTP 200 с {"success": false, "code": ..., "message": ...}.
        # Без проверки ошибка подписки выглядела бы как успех.
        try:
            data = response.json()
        except ValueError:
            data = None
        if isinstance(data, dict) and data.get("success") is False:
            code = data.get("code")
            message = data.get("message")
            details = ": ".join(str(part) for part in (code, message) if part)
            raise MaxAPIError(details or "MAX API returned success=false")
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

    async def set_webhook(
        self,
        bot_token: str,
        url: str,
        secret: str,
        update_types: list[str] | None = None,
    ) -> bool:
        await self._request(
            "POST",
            "/subscriptions",
            headers=self._auth_headers(bot_token),
            json={
                "url": url,
                "update_types": update_types or _WEBHOOK_UPDATE_TYPES,
                "secret": secret,
            },
        )
        return True

    async def set_commands(self, bot_token: str, commands: list[dict]) -> bool:
        """Меню команд бота в MAX (PATCH /me/commands)."""
        await self._request(
            "PATCH",
            "/me/commands",
            headers=self._auth_headers(bot_token),
            json={"commands": commands},
        )
        return True

    async def answer_callback(
        self,
        bot_token: str,
        callback_id: str,
        notification: str | None = None,
    ) -> bool:
        """Ответ на нажатие inline-кнопки (POST /answers)."""
        body = {"notification": notification} if notification else {}
        await self._request(
            "POST",
            "/answers",
            headers=self._auth_headers(bot_token),
            params={"callback_id": callback_id},
            json=body,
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
        self,
        bot_token: str,
        chat_id: str,
        text: str,
        buttons: list[list[dict]] | None = None,
        text_format: str | None = None,
    ) -> dict:
        # В актуальном MAX id личного диалога (chat_id) не равен id
        # пользователя (user_id): например, chat_id=688256407, а
        # user_id=23763276. Поэтому отправляем именно по chat_id.
        # Fallback на user_id — для старых записей, где recipient.chat_id
        # отсутствовал и в chat_id был сохранён sender.user_id.
        headers = self._auth_headers(bot_token)
        body: dict = {"text": text}
        if text_format:
            body["format"] = text_format
        if buttons:
            body["attachments"] = [
                {
                    "type": "inline_keyboard",
                    "payload": {"buttons": buttons},
                }
            ]
        try:
            response = await self._request(
                "POST",
                "/messages",
                headers=headers,
                params={"chat_id": chat_id},
                json=body,
            )
        except MaxAPIError as exc:
            if exc.status_code != 404:
                raise
            response = await self._request(
                "POST",
                "/messages",
                headers=headers,
                params={"user_id": chat_id},
                json=body,
            )
        return response.json()

    async def get_file(
        self, bot_token: str, file_id: str, max_bytes: int | None = None
    ) -> bytes:
        """Скачивает медиа из MAX.

        В актуальном MAX API вложение содержит payload.url — подписанную
        ссылку на медиа (отдельного GET /files/{fileId} в API нет).
        Токен бота на этот URL не отправляем, чтобы не утекал на CDN.
        Если передан не URL, а идентификатор — используется старый путь
        GET {base}/files/{id} (для совместимости со старыми записями).

        При заданном max_bytes читает поток чанками и прерывает чтение
        на лимите, а не грузит файл целиком в память (лимит приходит
        от MAX не всегда, поэтому проверяется на стороне клиента).
        """
        if file_id.startswith(("http://", "https://")):
            url = file_id
            headers = None
        else:
            url = f"{self._base_url}/files/{file_id}"
            headers = self._auth_headers(bot_token)
        async with self._http.stream("GET", url, headers=headers) as response:
            status = response.status_code
            if status in (401, 403):
                if headers is not None:
                    raise MaxAuthError("MAX rejected bot token", status_code=status)
                raise MaxAPIError(
                    f"MAX media URL rejected with {status}", status_code=status
                )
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


def get_max_client(request: Request) -> MaxClient:
    """FastAPI-зависимость: клиент MAX с общим httpx-клиентом из lifespan."""
    return MaxClient(http_client=request.app.state.http_client)
