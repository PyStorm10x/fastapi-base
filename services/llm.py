import json
import logging
import time
from abc import ABC, abstractmethod
from datetime import datetime
from typing import Any

import httpx
from pydantic import BaseModel, ValidationError

from config import settings

logger = logging.getLogger(__name__)

GIGACHAT_OAUTH_URL = "https://ngw.devices.sberbank.ru:9443/api/v2/oauth"
GIGACHAT_CHAT_URL = "https://gigachat.devices.sberbank.ru/api/v1/chat/completions"
NOT_RECOGNIZED_TITLE = "Не удалось распознать задачу"


class LLMError(Exception):
    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class LLMAuthError(LLMError):
    pass


class LLMUnavailable(LLMError):
    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message, status_code)
        self.retryable = True


class LLMInvalidResponse(LLMError):
    """Невалидный JSON/схема — LLM иногда «шумит», поэтому retryable."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.retryable = True


class TaskExtraction(BaseModel):
    title: str
    description: str | None = None
    due_at: datetime | None = None
    assignee: str | None = None


class LLMClient(ABC):
    @abstractmethod
    async def extract_task(self, transcript: str) -> TaskExtraction:
        ...


class StubLLMClient(LLMClient):
    """Детерминированный клиент для тестов."""

    def __init__(
        self,
        result: TaskExtraction | None = None,
        error: Exception | None = None,
    ) -> None:
        self._result = result or TaskExtraction(
            title="Позвонить Ивану",
            description="Позвонить Ивану завтра в 15:00",
            due_at=datetime.fromisoformat("2026-12-18T15:00:00+00:00"),
            assignee="Иван",
        )
        self._error = error
        self.calls: list[str] = []

    async def extract_task(self, transcript: str) -> TaskExtraction:
        self.calls.append(transcript)
        if self._error is not None:
            raise self._error
        return self._result


def _build_prompt(transcript: str) -> str:
    now_utc = datetime.now().astimezone().isoformat()
    return (
        "Извлеки задачу из транскрипта. Относительные даты "
        '("завтра", "в пятницу") вычисли от '
        f"{now_utc}. Верни ISO8601 для due_at. Если due_at не удаётся "
        "извлечь — null, не выдумывай. Если задача не извлекается — "
        f'верни title="{NOT_RECOGNIZED_TITLE}". '
        f"Транскрипт: {transcript}"
    )


class GigaChatClient(LLMClient):
    def __init__(
        self,
        http_client: httpx.AsyncClient,
        credentials: str | None = None,
        scope: str | None = None,
        oauth_url: str = GIGACHAT_OAUTH_URL,
        chat_url: str = GIGACHAT_CHAT_URL,
    ) -> None:
        self._http = http_client
        self._credentials = (
            credentials
            if credentials is not None
            else settings.gigachat_credentials
        )
        self._scope = scope if scope is not None else settings.gigachat_scope
        self._oauth_url = oauth_url
        self._chat_url = chat_url
        self._token: str | None = None
        self._token_expires_at: float = 0.0

    async def _get_token(self) -> str:
        if self._token and time.time() < self._token_expires_at - 60:
            return self._token
        try:
            response = await self._http.post(
                self._oauth_url,
                headers={
                    "Authorization": f"Basic {self._credentials}",
                    "RqUID": "00000000-0000-0000-0000-000000000000",
                    "Content-Type": "application/x-www-form-urlencoded",
                },
                data={
                    "scope": self._scope,
                    "grant_type": "client_credentials",
                },
            )
        except httpx.HTTPError as exc:
            raise LLMUnavailable("GigaChat OAuth network error") from exc
        if response.status_code in (401, 403):
            raise LLMAuthError("GigaChat OAuth rejected", response.status_code)
        if response.status_code >= 500 or response.status_code == 429:
            raise LLMUnavailable(
                "GigaChat OAuth unavailable", response.status_code
            )
        if response.status_code >= 400:
            raise LLMError("GigaChat OAuth error", response.status_code)
        data = response.json()
        self._token = data.get("access_token")
        if not self._token:
            raise LLMAuthError("GigaChat OAuth returned no token")
        expires_in = float(data.get("expires_in") or 1800)
        # expires_in в миллисекундах у GigaChat
        if expires_in > 100000:
            expires_in = expires_in / 1000
        self._token_expires_at = time.time() + expires_in
        return self._token

    async def extract_task(self, transcript: str) -> TaskExtraction:
        token = await self._get_token()
        schema = {
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "description": {"type": ["string", "null"]},
                "due_at": {"type": ["string", "null"]},
                "assignee": {"type": ["string", "null"]},
            },
            "required": ["title"],
        }
        body: dict[str, Any] = {
            "model": "GigaChat",
            "messages": [
                {"role": "system", "content": "Ты извлекаешь задачи."},
                {"role": "user", "content": _build_prompt(transcript)},
            ],
            "temperature": 0,
            "response_format": {
                "type": "json_schema",
                "json_schema": {"schema": schema},
            },
        }
        try:
            response = await self._http.post(
                self._chat_url,
                headers={"Authorization": f"Bearer {token}"},
                json=body,
            )
        except httpx.HTTPError as exc:
            raise LLMUnavailable("GigaChat network error") from exc

        if response.status_code in (401, 403):
            raise LLMAuthError("GigaChat rejected token", response.status_code)
        if response.status_code >= 500 or response.status_code == 429:
            raise LLMUnavailable(
                "GigaChat unavailable", response.status_code
            )
        if response.status_code >= 400:
            raise LLMError("GigaChat error", response.status_code)

        try:
            data = response.json()
            content = data["choices"][0]["message"]["content"]
            if isinstance(content, str):
                content = json.loads(content)
            return TaskExtraction.model_validate(content)
        except (KeyError, IndexError, ValueError, ValidationError) as exc:
            raise LLMInvalidResponse("GigaChat returned invalid JSON") from exc
