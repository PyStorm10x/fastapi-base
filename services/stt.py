import logging
import os
from abc import ABC, abstractmethod

import httpx

from config import settings

logger = logging.getLogger(__name__)

STUB_TRANSCRIPT = "Позвонить Ивану завтра в 15:00"


class STTUnavailable(Exception):
    """Все STT-провайдеры недоступны (не retryable — уже все попробовали)."""


class STTTransientError(Exception):
    """Временный сбой STT (сеть/таймаут) — имеет смысл повторить.

    Отделён от STTUnavailable, чтобы retry_async в воркере отличал
    одиночный сетевой сбой от «провайдер не настроен/не отвечает».
    """

    retryable = True


class STTProvider(ABC):
    @abstractmethod
    async def transcribe(self, file_bytes: bytes, mime: str) -> str: ...


class StubProvider(STTProvider):
    """Детерминированный провайдер для тестов."""

    def __init__(self, text: str = STUB_TRANSCRIPT) -> None:
        self._text = text

    async def transcribe(self, file_bytes: bytes, mime: str) -> str:
        return self._text


class GigaAMProvider(STTProvider):
    """GigaAM через HTTP-эндпоинт (по умолчанию локальный сервис)."""

    def __init__(
        self,
        http_client: httpx.AsyncClient | None = None,
        base_url: str | None = None,
    ) -> None:
        self._http = http_client
        self._base_url = (
            base_url or os.getenv("GIGAAM_URL", "http://localhost:8001")
        ).rstrip("/")

    async def transcribe(self, file_bytes: bytes, mime: str) -> str:
        try:
            if self._http is not None:
                response = await self._http.post(
                    f"{self._base_url}/transcribe",
                    files={"file": ("audio", file_bytes, mime)},
                )
            else:
                async with httpx.AsyncClient(timeout=30.0) as client:
                    response = await client.post(
                        f"{self._base_url}/transcribe",
                        files={"file": ("audio", file_bytes, mime)},
                    )
            response.raise_for_status()
            data = response.json()
            text = data.get("text")
            if not text:
                raise STTUnavailable("GigaAM returned empty transcript")
            return text
        except (STTUnavailable, STTTransientError):
            raise
        except (httpx.TimeoutException, httpx.ConnectError) as exc:
            raise STTTransientError("GigaAM network error") from exc
        except Exception as exc:
            raise STTUnavailable("GigaAM unavailable") from exc


class SaluteSpeechProvider(STTProvider):
    """SaluteSpeech API (может быть недоступен — обрабатывается fallback)."""

    def __init__(
        self,
        http_client: httpx.AsyncClient | None = None,
        api_key: str | None = None,
        base_url: str = "https://smartspeech.sber.ru/rest/v1",
    ) -> None:
        self._http = http_client
        self._api_key = api_key if api_key is not None else settings.salute_api_key
        self._base_url = base_url.rstrip("/")

    async def transcribe(self, file_bytes: bytes, mime: str) -> str:
        if not self._api_key:
            raise STTUnavailable("SaluteSpeech API key is not configured")
        headers = {"Authorization": f"Bearer {self._api_key}"}
        try:
            if self._http is not None:
                response = await self._http.post(
                    f"{self._base_url}/speech:recognize",
                    headers=headers,
                    params={"language": "ru-RU"},
                    content=file_bytes,
                )
            else:
                async with httpx.AsyncClient(timeout=30.0) as client:
                    response = await client.post(
                        f"{self._base_url}/speech:recognize",
                        headers=headers,
                        params={"language": "ru-RU"},
                        content=file_bytes,
                    )
            response.raise_for_status()
            data = response.json()
            # result может прийти и строкой, и списком фрагментов.
            # " ".join() по строке разобрал бы текст на отдельные буквы.
            result = data.get("result")
            if isinstance(result, str):
                text = result
            elif isinstance(result, list):
                text = " ".join(part for part in result if isinstance(part, str))
            else:
                text = ""
            text = data.get("text") or text
            if not text:
                raise STTUnavailable("SaluteSpeech returned empty transcript")
            return text
        except (STTUnavailable, STTTransientError):
            raise
        except (httpx.TimeoutException, httpx.ConnectError) as exc:
            raise STTTransientError("SaluteSpeech network error") from exc
        except Exception as exc:
            raise STTUnavailable("SaluteSpeech unavailable") from exc


def _build_provider(name: str, http_client: httpx.AsyncClient | None) -> STTProvider:
    if name == "stub":
        return StubProvider()
    if name == "salutespeech":
        return SaluteSpeechProvider(http_client=http_client)
    return GigaAMProvider(http_client=http_client)


def get_stt_provider(
    http_client: httpx.AsyncClient | None = None,
) -> STTProvider:
    """Возвращает провайдер с fallback-цепочкой по STT_PROVIDER."""
    primary_name = (settings.stt_provider or "stub").lower()

    if primary_name == "stub":
        return StubProvider()

    if primary_name == "gigaam":
        primary = GigaAMProvider(http_client=http_client)
        if settings.salute_api_key:
            secondary = SaluteSpeechProvider(http_client=http_client)
            return FallbackProvider(primary, secondary)
        return primary

    if primary_name == "salutespeech":
        primary = SaluteSpeechProvider(http_client=http_client)
        secondary = GigaAMProvider(http_client=http_client)
        return FallbackProvider(primary, secondary)

    logger.warning("Unknown STT_PROVIDER=%s, falling back to stub", primary_name)
    return StubProvider()


class FallbackProvider(STTProvider):
    def __init__(self, primary: STTProvider, secondary: STTProvider) -> None:
        self._primary = primary
        self._secondary = secondary

    async def transcribe(self, file_bytes: bytes, mime: str) -> str:
        primary_transient = False
        try:
            return await self._primary.transcribe(file_bytes, mime)
        except Exception as exc:  # noqa: BLE001
            primary_transient = isinstance(exc, STTTransientError)
            logger.warning("Primary STT provider failed: %s", type(exc).__name__)
        try:
            return await self._secondary.transcribe(file_bytes, mime)
        except Exception as exc:
            logger.warning("Secondary STT provider failed: %s", type(exc).__name__)
            # Если primary упал по сети, а secondary не настроен —
            # сохраняем признак транзиентности, чтобы retry_async
            # сделал повторную попытку.
            if primary_transient:
                raise STTTransientError("All STT providers failed transiently") from exc
            raise STTUnavailable("All STT providers failed") from exc
