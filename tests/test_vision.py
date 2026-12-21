import asyncio
import base64

import httpx
import pytest

from config import settings
from services.retry import is_retryable
from services.vision import (
    STUB_IMAGE_TEXT,
    FallbackProvider,
    GigaChatVisionProvider,
    StubProvider,
    TesseractProvider,
    VisionProvider,
    VisionUnavailable,
    get_vision_provider,
)


def test_stub_provider_returns_stub_text():
    provider = StubProvider()
    text = asyncio.run(provider.extract_text(b"fake-image", "image/jpeg"))
    assert text == STUB_IMAGE_TEXT


def test_stub_provider_custom_text():
    provider = StubProvider("custom text")
    text = asyncio.run(provider.extract_text(b"fake-image", "image/jpeg"))
    assert text == "custom text"


def test_get_vision_provider_stub():
    settings.vision_provider = "stub"
    provider = get_vision_provider()
    assert isinstance(provider, StubProvider)


def test_get_vision_provider_tesseract():
    settings.vision_provider = "tesseract"
    provider = get_vision_provider()
    assert isinstance(provider, TesseractProvider)


def test_get_vision_provider_gigachat():
    settings.vision_provider = "gigachat"
    provider = get_vision_provider()
    assert isinstance(provider, GigaChatVisionProvider)


def test_get_vision_provider_auto():
    settings.vision_provider = "auto"
    provider = get_vision_provider()
    assert isinstance(provider, FallbackProvider)


def test_get_vision_provider_unknown_falls_back_to_stub(caplog):
    import logging

    caplog.set_level(logging.WARNING)
    settings.vision_provider = "unknown_provider"
    provider = get_vision_provider()
    assert isinstance(provider, StubProvider)
    assert "Unknown VISION_PROVIDER" in caplog.text


def test_vision_unavailable_not_retryable():
    exc = VisionUnavailable("all down")
    assert not is_retryable(exc)


def test_vision_unavailable_with_status_code():
    """VisionUnavailable принимает status_code без TypeError."""
    exc = VisionUnavailable("msg", status_code=503)
    assert exc.status_code == 503
    assert str(exc) == "msg"


def test_gigachat_vision_provider_raises_vision_unavailable_on_5xx():
    """503 на chat/completions → VisionUnavailable(status_code=503)."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/oauth"):
            return httpx.Response(200, json={"access_token": "tok"})
        return httpx.Response(503, json={"error": "unavailable"})

    async def run():
        http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        try:
            provider = GigaChatVisionProvider(http_client=http)
            await provider.extract_text(b"fake-image", "image/jpeg")
        finally:
            await http.aclose()

    with pytest.raises(VisionUnavailable) as exc_info:
        asyncio.run(run())
    assert exc_info.value.status_code == 503
    # Bare VisionUnavailable (без status_code) — не retryable, как было
    assert not is_retryable(VisionUnavailable())


class FailingVision(VisionProvider):
    async def extract_text(self, image_bytes: bytes, mime: str) -> str:
        raise VisionUnavailable("primary down")


class WorkingVision(VisionProvider):
    async def extract_text(self, image_bytes: bytes, mime: str) -> str:
        return "secondary text"


def test_fallback_provider_uses_secondary():
    provider = FallbackProvider(FailingVision(), WorkingVision())
    text = asyncio.run(provider.extract_text(b"x", "image/jpeg"))
    assert text == "secondary text"


def test_fallback_provider_primary_ok():
    provider = FallbackProvider(WorkingVision(), WorkingVision())
    text = asyncio.run(provider.extract_text(b"x", "image/jpeg"))
    assert text == "secondary text"  # primary returns same text


def test_fallback_provider_both_fail():
    provider = FallbackProvider(FailingVision(), FailingVision())
    with pytest.raises(VisionUnavailable):
        asyncio.run(provider.extract_text(b"x", "image/jpeg"))


class FakeGigaChatVision(GigaChatVisionProvider):
    """GigaChatVisionProvider с моком HTTP через MockTransport."""

    def __init__(self, responses: list[dict]):
        super().__init__()
        self._responses = list(responses)
        self._call_count = 0
        self._token = "fake-token"
        self._token_expires_at = 9999999999.0

        # Мок HTTP клиента
        def handler(request: httpx.Request) -> httpx.Response:
            if self._call_count < len(self._responses):
                resp = self._responses[self._call_count]
                self._call_count += 1
                return httpx.Response(200, json=resp)
            return httpx.Response(500, json={"error": "No more responses"})

        self._http = httpx.AsyncClient(transport=httpx.MockTransport(handler))

    async def _get_token(self) -> str:
        return self._token


def test_gigachat_vision_success():
    """GigaChatVisionProvider с моком возвращает текст."""
    response_data = {"choices": [{"message": {"content": "Извлечённый текст"}}]}

    async def run():
        provider = FakeGigaChatVision([response_data])
        text = await provider.extract_text(b"fake-image", "image/jpeg")
        return text

    text = asyncio.run(run())
    assert text == "Извлечённый текст"


def test_gigachat_vision_empty_response():
    """Пустой ответ → VisionUnavailable."""
    response_data = {"choices": [{"message": {"content": ""}}]}

    async def run():
        provider = FakeGigaChatVision([response_data])
        await provider.extract_text(b"fake-image", "image/jpeg")

    with pytest.raises(VisionUnavailable):
        asyncio.run(run())


def test_gigachat_vision_list_content():
    """content как список частей → склейка текста."""
    response_data = {
        "choices": [
            {
                "message": {
                    "content": [
                        {"type": "text", "text": "Часть 1"},
                        {"type": "text", "text": "Часть 2"},
                    ]
                }
            }
        ]
    }

    async def run():
        provider = FakeGigaChatVision([response_data])
        text = await provider.extract_text(b"fake-image", "image/jpeg")
        return text

    text = asyncio.run(run())
    assert text == "Часть 1 Часть 2"


def _pytesseract_available() -> bool:
    try:
        import pytesseract  # noqa: F401

        return True
    except ImportError:
        return False


# Минимальный валидный PNG 1x1: Image.open() читает настоящий файл, а
# распознавание подменяется моком pytesseract. Без валидного изображения
# PIL падает с UnidentifiedImageError (в CI pytesseract установлен, и
# skipif не срабатывает).
_PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk"
    "YPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="
)


@pytest.mark.skipif(not _pytesseract_available(), reason="pytesseract not installed")
def test_tesseract_provider_mock():
    """TesseractProvider с моком pytesseract."""
    import sys
    from unittest.mock import MagicMock, patch

    mock_pytesseract = MagicMock()
    mock_pytesseract.image_to_string.return_value = "OCR текст"

    with patch.dict(sys.modules, {"pytesseract": mock_pytesseract}):
        provider = TesseractProvider()
        text = asyncio.run(provider.extract_text(_PNG_1X1, "image/png"))
        assert text == "OCR текст"
