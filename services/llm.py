import json
import logging
import time
from abc import ABC, abstractmethod
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import httpx
from fastapi import Request
from pydantic import BaseModel, ValidationError

from config import settings
from services.extraction_templates import (
    CrmActivityExtraction,
    ExpenseItem,
    ExtractionTemplate,
    FieldReportExtraction,
    FinanceExtraction,
    FinanceItem,
    IncidentItem,
    ShiftHandoverExtraction,
    TaskExtraction,
    TaskFinanceExtraction,
)

__all__ = [
    "NOT_RECOGNIZED_TITLE",
    "GigaChatClient",
    "LLMAuthError",
    "LLMClient",
    "LLMError",
    "LLMInvalidResponse",
    "LLMUnavailable",
    "StubLLMClient",
    "TaskExtraction",
]

logger = logging.getLogger(__name__)

GIGACHAT_OAUTH_URL = "https://ngw.devices.sberbank.ru:9443/api/v2/oauth"
GIGACHAT_CHAT_URL = "https://api.giga.chat/v2/chat/completions"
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


class LLMClient(ABC):
    @abstractmethod
    async def extract(
        self,
        transcript: str,
        template: ExtractionTemplate,
        *,
        retried: bool = False,
    ) -> BaseModel: ...

    async def generate(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        temperature: float = 0.9,
    ) -> str:
        """Свободный текст по промпту (без JSON-схемы)."""
        raise NotImplementedError


def get_llm_client(request: Request) -> LLMClient:
    """LLM-клиент для HTTP-роутов (общий на приложение).

    В проде создаётся в lifespan (`app.state.llm_client`). В тестах и
    локальной разработке без настроенных credentials возвращается
    детерминированная заглушка — сервисы тогда используют fallback.
    """
    client = getattr(request.app.state, "llm_client", None)
    if client is not None:
        return client
    credentials = (settings.gigachat_credentials or "").strip()
    http_client = getattr(request.app.state, "http_client", None)
    if not credentials or credentials == "change-me" or http_client is None:
        return StubLLMClient()
    return GigaChatClient(http_client=http_client)


def _stub_task() -> TaskExtraction:
    return TaskExtraction(
        title="Позвонить Ивану",
        description="Позвонить Ивану завтра в 15:00",
        due_at=datetime.now(UTC),
        assignee="Иван",
    )


def _stub_task_finance() -> TaskFinanceExtraction:
    return TaskFinanceExtraction(
        title="Позвонить Ивану",
        description="Позвонить Ивану завтра в 15:00",
        due_at=datetime.now(UTC),
        assignee="Иван",
        items=[
            FinanceItem(
                entry_type="expense",
                amount=3500.0,
                currency="RUB",
                category="Материалы",
                vendor="Леруа",
                payment_method="card",
                occurred_at=datetime.now(UTC),
            ),
            FinanceItem(
                entry_type="income",
                amount=50000.0,
                currency="RUB",
                vendor="ООО Ромашка",
                payment_method="transfer",
                occurred_at=datetime.now(UTC),
            ),
        ],
    )


def _stub_crm_activity() -> CrmActivityExtraction:
    return CrmActivityExtraction(
        company_name="ООО Ромашка",
        contact_person="Иван Петров",
        next_action="Отправить коммерческое предложение",
        next_action_date=datetime.now(UTC),
        deal_value=150000.0,
        sentiment="positive",
        raw_notes="Обсудили условия поставки",
    )


def _stub_field_report() -> FieldReportExtraction:
    return FieldReportExtraction(
        report_type=["expense", "incident"],
        expenses=[
            ExpenseItem(
                amount=1200.0,
                currency="RUB",
                category="материалы",
                vendor="СтройБаза",
                payment_method="card",
                object="Объект 1",
            )
        ],
        incidents=[
            IncidentItem(
                description="Протечка крана",
                priority="medium",
                assignee="Петров",
            )
        ],
        raw_notes="Смена на объекте 1",
    )


def _stub_shift_handover() -> ShiftHandoverExtraction:
    return ShiftHandoverExtraction(
        shift_status="completed_with_issues",
        equipment_issues=["Не работает насос №2"],
        inventory_notes="Остаток цемента 5 мешков",
        safety_incidents=[],
        next_shift_recommendations="Проверить насос",
    )


def _stub_finance() -> FinanceExtraction:
    return FinanceExtraction(
        items=[
            FinanceItem(
                entry_type="expense",
                amount=3500.0,
                currency="RUB",
                category="Материалы",
                vendor="Леруа",
                payment_method="cash",
                occurred_at=datetime.now(UTC),
            ),
            FinanceItem(
                entry_type="income",
                amount=50000.0,
                currency="RUB",
                vendor="ООО Ромашка",
                payment_method="transfer",
                occurred_at=datetime.now(UTC),
            ),
        ],
        raw_notes="Купил цемент 3500 рублей, получил оплату 50000 рублей",
    )


_STUB_TEMPLATE_FACTORIES: dict[str, Any] = {
    "task_finance": _stub_task_finance,
    "task": _stub_task,
    "crm_activity": _stub_crm_activity,
    "field_report": _stub_field_report,
    "shift_handover": _stub_shift_handover,
    "finance": _stub_finance,
}


class StubLLMClient(LLMClient):
    """Детерминированный клиент для тестов."""

    def __init__(
        self,
        result: BaseModel | None = None,
        error: Exception | None = None,
        generation_text: str = "",
    ) -> None:
        self._result = result or _stub_task()
        self._error = error
        self._generation_text = generation_text
        self.calls: list[str] = []
        self.generations: list[tuple[str, str, float]] = []

    async def extract(self, transcript: str, template: ExtractionTemplate) -> BaseModel:
        self.calls.append(transcript)
        if self._error is not None:
            raise self._error
        if isinstance(self._result, template.model_class):
            return self._result
        return _STUB_TEMPLATE_FACTORIES[template.name]()

    async def generate(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        temperature: float = 0.9,
    ) -> str:
        if self._error is not None:
            raise self._error
        self.generations.append((system_prompt, user_prompt, temperature))
        return self._generation_text


def _build_prompt(transcript: str, template: ExtractionTemplate) -> str:
    now_utc = datetime.now().astimezone().isoformat()
    parts = [
        (f"Верни JSON строго по схеме `{template.name}`. Не добавляй поля вне схемы."),
        (
            'Относительные даты ("завтра", "в пятницу") вычисли от '
            f"{now_utc}. Для полей типа datetime верни ISO8601."
        ),
        (
            "Если поле необязательное и его нет в тексте — верни null "
            "(или не включай, если поле не required)."
        ),
    ]
    parts.append(
        "Поля-описания (description, raw_notes, next_shift_recommendations) "
        "заполняй связным текстом из контекста, а не копируй заголовок."
    )
    if template.name == "task":
        parts.append(
            "description — развёрнутое описание задачи из контекста "
            "(что сделать, детали, место, участники), 1–2 предложения; "
            "не повторяй title дословно. Если деталей в тексте нет — "
            "сформулируй суть задачи по смыслу."
        )
        parts.append(
            f'Если задача не извлекается — верни title="{NOT_RECOGNIZED_TITLE}".'
        )
    if template.name == "task_finance":
        parts.append(
            "В одном сообщении может быть задача, финансовые операции или "
            "и то и другое. title/description/due_at/assignee заполни, если "
            "есть поручение или дело; если задачи нет — title=null. items — "
            "все доходы, расходы и переводы из текста или чека: entry_type "
            "(income — приход, expense — расход/перевод со счёта), amount, "
            "currency, category, vendor, description, occurred_at, "
            "payment_method (cash, card, transfer, unknown). Одну и ту же "
            "операцию не дублируй. Если нет ни задачи, ни операций — "
            f'верни title="{NOT_RECOGNIZED_TITLE}", items=[].'
        )
    parts.append(f"Транскрипт: {transcript}")
    return " ".join(parts)


class GigaChatClient(LLMClient):
    def __init__(
        self,
        http_client: httpx.AsyncClient,
        credentials: str | None = None,
        scope: str | None = None,
        oauth_url: str = GIGACHAT_OAUTH_URL,
        chat_url: str | None = None,
        model: str | None = None,
    ) -> None:
        self._http = http_client
        self._credentials = (
            credentials if credentials is not None else settings.gigachat_credentials
        )
        self._scope = scope if scope is not None else settings.gigachat_scope
        self._oauth_url = oauth_url
        self._chat_url = chat_url or settings.gigachat_chat_url
        self._model = model or settings.gigachat_model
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
                    # GigaChat требует уникальный RqUID на каждый
                    # OAuth-вызов; фиксированный нулевой может быть отклонён.
                    "RqUID": str(uuid4()),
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
            raise LLMUnavailable("GigaChat OAuth unavailable", response.status_code)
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

    @staticmethod
    def _extract_content(data: dict[str, Any]) -> Any:
        """Текст ответа GigaChat: v2 (messages[].content[].text) и v1
        (choices[0].message.content) — оба формата."""
        if isinstance(data.get("messages"), list) and data["messages"]:
            content = data["messages"][0].get("content")
        else:
            content = data["choices"][0]["message"]["content"]
        if isinstance(content, list):
            parts = [
                part.get("text", "")
                for part in content
                if isinstance(part, dict) and "text" in part
            ]
            return "".join(parts)
        return content

    async def _chat(
        self,
        body: dict[str, Any],
        *,
        retried: bool = False,
    ) -> dict[str, Any]:
        token = await self._get_token()
        try:
            response = await self._http.post(
                self._chat_url,
                headers={"Authorization": f"Bearer {token}"},
                json=body,
            )
        except httpx.HTTPError as exc:
            raise LLMUnavailable("GigaChat network error") from exc

        if response.status_code in (401, 403):
            # Токен отклонён: сбрасываем кэш, иначе все следующие
            # вызовы пойдут с тем же отвергнутым токеном до истечения
            # срока (~30 мин) и будут падать permanent-ошибкой.
            self._token = None
            self._token_expires_at = 0.0
            if not retried:
                return await self._chat(body, retried=True)
            raise LLMAuthError("GigaChat rejected token", response.status_code)
        if response.status_code >= 500 or response.status_code == 429:
            raise LLMUnavailable("GigaChat unavailable", response.status_code)
        if response.status_code >= 400:
            raise LLMError("GigaChat error", response.status_code)
        try:
            data = response.json()
        except ValueError as exc:
            raise LLMInvalidResponse("GigaChat returned invalid JSON") from exc
        if not isinstance(data, dict):
            raise LLMInvalidResponse("GigaChat returned invalid JSON")
        return data

    async def extract(
        self,
        transcript: str,
        template: ExtractionTemplate,
        *,
        retried: bool = False,
    ) -> BaseModel:
        # Схема берётся из Pydantic-модели шаблона (model_json_schema()).
        # Передаём как есть, включая $defs для вложенных моделей
        # (ExpenseItem/IncidentItem).
        #
        # Формат актуального GigaChat API (v2, model_options):
        # response_format = {"type": "json_schema", "schema": ...,
        # "strict": true}. На v1 вложенный json_schema.schema даёт 400
        # "Empty schema with json format type is not supported", а
        # плоский schema игнорируется моделью.
        schema = template.json_schema
        body: dict[str, Any] = {
            "model": self._model,
            "messages": [
                {
                    "role": "system",
                    "content": [
                        {
                            "text": (
                                f"Ты извлекаешь данные по шаблону {template.name}. "
                                "Пиши по-русски; описания составляй из контекста."
                            )
                        }
                    ],
                },
                {
                    "role": "user",
                    "content": [{"text": _build_prompt(transcript, template)}],
                },
            ],
            "model_options": {
                "temperature": 0,
                "response_format": {
                    "type": "json_schema",
                    "schema": schema,
                    "strict": True,
                },
            },
        }
        data = await self._chat(body, retried=retried)
        try:
            content = self._extract_content(data)
            if content is None:
                # GigaChat иногда возвращает content: null; json.loads(None)
                # бросил бы TypeError, который не ловится ниже.
                raise ValueError("empty content")
            if isinstance(content, str):
                content = json.loads(content)
            return template.model_class.model_validate(content)
        except (KeyError, IndexError, TypeError, ValueError, ValidationError) as exc:
            raise LLMInvalidResponse("GigaChat returned invalid JSON") from exc

    async def generate(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        temperature: float = 0.9,
    ) -> str:
        """Свободный текст: «Дать пинка» и «Дать совет»."""
        body: dict[str, Any] = {
            "model": self._model,
            "messages": [
                {
                    "role": "system",
                    "content": [{"text": system_prompt}],
                },
                {
                    "role": "user",
                    "content": [{"text": user_prompt}],
                },
            ],
            "model_options": {"temperature": temperature},
        }
        data = await self._chat(body)
        try:
            content = self._extract_content(data)
        except (KeyError, IndexError, TypeError) as exc:
            raise LLMInvalidResponse("GigaChat returned no content") from exc
        if content is None:
            raise LLMInvalidResponse("GigaChat returned empty content")
        if not isinstance(content, str):
            raise LLMInvalidResponse("GigaChat returned invalid content")
        return content.strip()
