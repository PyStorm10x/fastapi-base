import base64
import logging
import os
import time
from abc import ABC, abstractmethod
from typing import Any

import httpx

from config import settings
from services.gigachat_auth import get_access_token

logger = logging.getLogger(__name__)

STUB_IMAGE_TEXT = "Купил цемент 5 мешков, 3500 рублей, Леруа, наличные"

VISION_EXTRACT_PROMPT = (
    "Извлеки весь текст с изображения. Верни только текст, без "
    "комментариев. Если на изображении чек/документ — сохрани "
    "структуру (строки, суммы, даты)."
)


class VisionUnavailable(Exception):
    """Все Vision-провайдеры недоступны (не retryable — уже все
    попробовали)."""

    def __init__(self, message: str = "", status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class VisionProvider(ABC):
    @abstractmethod
    async def extract_text(
        self, image_bytes: bytes, mime: str, *, retried: bool = False
    ) -> str: ...


class StubProvider(VisionProvider):
    """Детерминированный провайдер для тестов."""

    def __init__(self, text: str = STUB_IMAGE_TEXT) -> None:
        self._text = text

    async def extract_text(self, image_bytes: bytes, mime: str) -> str:
        return self._text


class GigaChatVisionProvider(VisionProvider):
    """GigaChat multimodal: два вызова (vision → свободный текст,
    потом LLM извлекает данные по шаблону)."""

    def __init__(
        self,
        http_client: httpx.AsyncClient | None = None,
        chat_url: str | None = None,
    ) -> None:
        self._http = http_client
        self._chat_url = chat_url or os.getenv(
            "GIGACHAT_CHAT_URL",
            "https://gigachat.devices.sberbank.ru/api/v1/chat/completions",
        )
        self._token: str | None = None
        self._token_expires_at: float = 0.0

    async def _get_token(self) -> str:
        if self._token and time.time() < self._token_expires_at - 60:
            return self._token
        token, expires_in = await get_access_token(self._http)
        self._token = token
        self._token_expires_at = time.time() + expires_in
        return token

    async def extract_text(
        self, image_bytes: bytes, mime: str, *, retried: bool = False
    ) -> str:
        token = await self._get_token()
        data_url = f"data:{mime};base64,{base64.b64encode(image_bytes).decode()}"
        body: dict[str, Any] = {
            "model": "GigaChat",
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "text",
                            "text": VISION_EXTRACT_PROMPT,
                        },
                        {
                            "type": "image_url",
                            "image_url": {"url": data_url},
                        },
                    ],
                },
            ],
            "temperature": 0,
        }
        try:
            if self._http is not None:
                response = await self._http.post(
                    self._chat_url,
                    headers={"Authorization": f"Bearer {token}"},
                    json=body,
                )
            else:
                async with httpx.AsyncClient(timeout=60.0) as client:
                    response = await client.post(
                        self._chat_url,
                        headers={"Authorization": f"Bearer {token}"},
                        json=body,
                    )
        except httpx.HTTPError as exc:
            raise VisionUnavailable("GigaChat Vision network error") from exc

        if response.status_code in (401, 403):
            # Сбрасываем кэш токена, иначе следующий вызов повторит
            # запрос с тем же отвергнутым токеном.
            self._token = None
            self._token_expires_at = 0.0
            if not retried:
                return await self.extract_text(image_bytes, mime, retried=True)
            raise VisionUnavailable(
                "GigaChat Vision rejected token",
                status_code=response.status_code,
            )
        if response.status_code >= 500 or response.status_code == 429:
            raise VisionUnavailable(
                "GigaChat Vision unavailable",
                status_code=response.status_code,
            )
        if response.status_code >= 400:
            raise VisionUnavailable(
                "GigaChat Vision error", status_code=response.status_code
            )

        try:
            data = response.json()
            content = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, ValueError) as exc:
            raise VisionUnavailable("GigaChat Vision invalid response") from exc

        if isinstance(content, list):
            # content может быть списком частей
            parts = [
                part.get("text", "")
                for part in content
                if isinstance(part, dict) and part.get("type") == "text"
            ]
            content = " ".join(parts)

        text = str(content).strip() if content else ""
        if not text:
            raise VisionUnavailable("GigaChat Vision returned empty text")
        return text


class TesseractProvider(VisionProvider):
    """Локальный OCR через pytesseract (системная зависимость:
    tesseract-ocr + tesseract-ocr-rus)."""

    async def extract_text(self, image_bytes: bytes, mime: str) -> str:
        try:
            import pytesseract
            from PIL import Image
        except ImportError as exc:
            raise VisionUnavailable("pytesseract/pillow not installed") from exc

        from io import BytesIO

        try:
            with Image.open(BytesIO(image_bytes)) as img:
                text = pytesseract.image_to_string(img, lang="rus+eng")
        except Exception:  # noqa: BLE001
            # Пробуем fallback на eng, если rus не установлен
            try:
                with Image.open(BytesIO(image_bytes)) as img:
                    text = pytesseract.image_to_string(img, lang="eng")
            except Exception as exc:
                raise VisionUnavailable("Tesseract failed") from exc

        text = text.strip()
        if not text:
            raise VisionUnavailable("Tesseract returned empty text")
        return text


class FallbackProvider(VisionProvider):
    def __init__(self, primary: VisionProvider, secondary: VisionProvider) -> None:
        self._primary = primary
        self._secondary = secondary

    async def extract_text(self, image_bytes: bytes, mime: str) -> str:
        try:
            return await self._primary.extract_text(image_bytes, mime)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Primary Vision provider failed: %s", type(exc).__name__)
        try:
            return await self._secondary.extract_text(image_bytes, mime)
        except Exception as exc:
            logger.warning("Secondary Vision provider failed: %s", type(exc).__name__)
            raise VisionUnavailable("All Vision providers failed") from exc


def _build_provider(name: str, http_client: httpx.AsyncClient | None) -> VisionProvider:
    if name == "stub":
        return StubProvider()
    if name == "tesseract":
        return TesseractProvider()
    if name == "gigachat":
        return GigaChatVisionProvider(http_client=http_client)
    if name == "auto":
        primary = GigaChatVisionProvider(http_client=http_client)
        secondary = TesseractProvider()
        return FallbackProvider(primary, secondary)
    logger.warning("Unknown VISION_PROVIDER=%s, falling back to stub", name)
    return StubProvider()


def get_vision_provider(
    http_client: httpx.AsyncClient | None = None,
) -> VisionProvider:
    """Возвращает провайдер с fallback-цепочкой по VISION_PROVIDER."""
    primary_name = (settings.vision_provider or "stub").lower()
    return _build_provider(primary_name, http_client)
