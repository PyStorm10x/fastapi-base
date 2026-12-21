"""Тесты worker: ветвление по message_type (text/image/document)."""

from datetime import UTC, datetime
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

import services.retry as retry_module
import worker
from max_integration.client import MaxFileTooLarge
from max_integration.models import VoiceMessage
from services.crypto import encrypt
from services.document import (
    DocumentProvider,
    DocumentUnavailable,
    FallbackDocumentProvider,
)
from services.extraction_templates import (
    FinanceExtraction,
    FinanceItem,
    TaskExtraction,
)
from services.llm import StubLLMClient
from services.stt import STTProvider
from services.vision import (
    STUB_IMAGE_TEXT,
    VisionProvider,
    VisionUnavailable,
)
from services.vision import (
    StubProvider as VisionStubProvider,
)
from settings_app.models import MaxBot
from tasks_app.models import Task
from users_app.models import User


class FakeMaxClient:
    def __init__(self, files: dict[str, bytes] | None = None) -> None:
        self.files = files or {}
        self.sent: list[tuple[str, str, str]] = []
        self.sent_buttons: list[object] = []
        self.file_calls: list[tuple[str, str]] = []

    async def get_file(
        self, bot_token: str, file_id: str, max_bytes: int | None = None
    ) -> bytes:
        self.file_calls.append((bot_token, file_id))
        data = self.files.get(file_id, b"file-bytes")
        # Эмулируем контракт реального клиента: обрыв на лимите.
        if max_bytes is not None and len(data) > max_bytes:
            raise MaxFileTooLarge("file exceeds limit")
        return data

    async def send_message(
        self, bot_token: str, chat_id: str, text: str, buttons=None
    ) -> dict:
        self.sent.append((bot_token, chat_id, text))
        self.sent_buttons.append(buttons)
        return {"ok": True}


class FakeRedis:
    def __init__(self) -> None:
        self.data: dict[str, str] = {}
        self.published: list[tuple[str, str]] = []

    async def set(self, key: str, value: str, ex: int | None = None) -> None:
        self.data[key] = value

    async def get(self, key: str) -> str | None:
        return self.data.get(key)

    async def publish(self, channel: str, message: str) -> int:
        self.published.append((channel, message))
        return 1


class CountingSTT(STTProvider):
    def __init__(self, result: str = "stt transcript") -> None:
        self.result = result
        self.calls = 0

    async def transcribe(self, file_bytes: bytes, mime: str) -> str:
        self.calls += 1
        return self.result


class FakeVision(VisionProvider):
    def __init__(
        self, result: str = "vision transcript", error: Exception | None = None
    ) -> None:
        self.result = result
        self.error = error
        self.calls: list[tuple[bytes, str]] = []

    async def extract_text(self, image_bytes: bytes, mime: str) -> str:
        self.calls.append((image_bytes, mime))
        if self.error is not None:
            raise self.error
        return self.result


class FakeDocument(DocumentProvider):
    def __init__(
        self,
        result: str = "document transcript",
        error: Exception | None = None,
    ) -> None:
        self.result = result
        self.error = error
        self.calls: list[tuple[bytes, str, str]] = []

    async def extract_text(self, file_bytes: bytes, filename: str, mime: str) -> str:
        self.calls.append((file_bytes, filename, mime))
        if self.error is not None:
            raise self.error
        return self.result


class FakeLLM:
    def __init__(self, result) -> None:
        self.result = result
        self.calls: list[str] = []

    async def extract(self, transcript: str, template):
        self.calls.append(transcript)
        return self.result


def _finance_single() -> FinanceExtraction:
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
            )
        ],
        raw_notes="Купил цемент 3500 рублей",
    )


def _task_extraction() -> TaskExtraction:
    return TaskExtraction(
        title="Позвонить Ивану",
        description=None,
        due_at=None,
        assignee="Иван",
    )


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    async def _sleep(_delay):
        return None

    monkeypatch.setattr(retry_module.asyncio, "sleep", _sleep)


@pytest.fixture
async def factory(db_engine):
    session_factory = async_sessionmaker(db_engine, expire_on_commit=False)
    async with session_factory() as session:
        session.add(
            User(
                id=1,
                email="media@example.com",
                hashed_password="not-used-in-tests",
                extraction_template="task",
            )
        )
        await session.flush()
        session.add(
            MaxBot(
                user_id=1,
                bot_token_encrypted=encrypt("bot-token"),
                webhook_secret_encrypted=encrypt("hook-secret"),
                max_bot_id="max-bot-1",
                is_active=True,
            )
        )
        await session.commit()
    return session_factory


async def _set_template(factory, template_name: str) -> None:
    async with factory() as session:
        user = await session.get(User, 1)
        user.extraction_template = template_name
        await session.commit()


async def _add_voice(
    factory,
    voice_id: int,
    message_type: str,
    *,
    text_content: str | None = None,
    file_id: str | None = None,
    file_url: str | None = None,
    original_filename: str | None = None,
) -> None:
    async with factory() as session:
        session.add(
            VoiceMessage(
                id=voice_id,
                user_id=1,
                max_message_id=f"msg-{voice_id}",
                message_type=message_type,
                text_content=text_content,
                file_id=file_id,
                file_url=file_url,
                original_filename=original_filename,
                chat_id="777",
            )
        )
        await session.commit()


def _ctx(
    factory,
    *,
    max_client=None,
    stt=None,
    vision=None,
    document=None,
    llm=None,
    redis=None,
):
    return {
        "session_factory": factory,
        "max_client": max_client or FakeMaxClient(),
        "stt_provider": stt or CountingSTT(),
        "vision_provider": vision or VisionStubProvider(),
        "document_provider": document or FakeDocument(),
        "llm_client": llm or StubLLMClient(),
        "redis": redis if redis is not None else FakeRedis(),
    }


async def _tasks(factory) -> list[Task]:
    async with factory() as session:
        return list((await session.scalars(select(Task))).all())


async def test_text_finance_creates_task(factory):
    await _set_template(factory, "finance")
    await _add_voice(
        factory,
        1,
        "text",
        text_content="Купил цемент 3500 рублей",
    )
    stt = CountingSTT()
    vision = FakeVision()
    llm = FakeLLM(_finance_single())
    ctx = _ctx(factory, stt=stt, vision=vision, llm=llm)

    await worker.process_voice(ctx, 1)

    tasks = await _tasks(factory)
    assert len(tasks) == 1
    assert tasks[0].template_type == "finance"
    assert tasks[0].title == "Расход: 3500 RUB"
    assert tasks[0].extracted_data["items"][0]["amount"] == 3500.0
    assert stt.calls == 0
    assert vision.calls == []
    assert llm.calls == ["Купил цемент 3500 рублей"]

    async with factory() as session:
        voice = await session.get(VoiceMessage, 1)
        assert voice.transcript == "Купил цемент 3500 рублей"

    assert len(ctx["max_client"].sent) == 1
    assert ctx["max_client"].sent[0][2] == "Расход: 3500 RUB"
    assert '"status": "done"' in ctx["redis"].data["voice:msg-1"]


async def test_text_task_creates_task(factory):
    await _add_voice(factory, 1, "text", text_content="Позвонить Ивану")
    stt = CountingSTT()
    ctx = _ctx(factory, stt=stt, llm=FakeLLM(_task_extraction()))

    await worker.process_voice(ctx, 1)

    tasks = await _tasks(factory)
    assert len(tasks) == 1
    assert tasks[0].template_type == "task"
    assert tasks[0].title == "Позвонить Ивану"
    assert stt.calls == 0
    assert "Задача создана" in ctx["max_client"].sent[0][2]
    # Меню кнопок в ответах воркера не прикрепляется — только на /start.
    assert ctx["max_client"].sent_buttons == [None]


async def test_text_task_reply_has_human_readable_due_date(factory):
    await _add_voice(factory, 1, "text", text_content="Создать пет-проект")
    extraction = TaskExtraction(
        title="Создавать пет-проект на Django",
        description="Сделать учебный проект на Django",
        due_at=datetime(2026, 12, 11, 0, 0, tzinfo=UTC),
        assignee=None,
    )
    ctx = _ctx(factory, llm=FakeLLM(extraction))

    await worker.process_voice(ctx, 1)

    reply = ctx["max_client"].sent[0][2]
    assert reply == (
        "Задача создана: Создавать пет-проект на Django, срок: 11.12.2026 в 00:00"
    )
    assert "T00:00:00" not in reply


async def test_text_empty_content_fails(factory):
    await _add_voice(factory, 1, "text", text_content="   ")
    llm = FakeLLM(_task_extraction())
    ctx = _ctx(factory, llm=llm)

    await worker.process_voice(ctx, 1)

    assert await _tasks(factory) == []
    assert llm.calls == []
    assert len(ctx["max_client"].sent) == 1
    assert "Не смог обработать" in ctx["max_client"].sent[0][2]
    assert '"status": "failed"' in ctx["redis"].data["voice:msg-1"]


async def test_image_finance_creates_task(factory):
    await _set_template(factory, "finance")
    await _add_voice(factory, 1, "image", file_id="img-1")
    max_client = FakeMaxClient({"img-1": b"jpeg-bytes"})
    stt = CountingSTT()
    vision = FakeVision("Чек: цемент 3500 рублей")
    llm = FakeLLM(_finance_single())
    ctx = _ctx(
        factory,
        max_client=max_client,
        stt=stt,
        vision=vision,
        llm=llm,
    )

    await worker.process_voice(ctx, 1)

    tasks = await _tasks(factory)
    assert len(tasks) == 1
    assert tasks[0].template_type == "finance"
    assert tasks[0].title == "Расход: 3500 RUB"
    assert stt.calls == 0
    assert len(vision.calls) == 1
    assert vision.calls[0] == (b"jpeg-bytes", "image/jpeg")
    assert llm.calls == ["Чек: цемент 3500 рублей"]
    assert max_client.file_calls == [("bot-token", "img-1")]


async def test_image_vision_unavailable_fails(factory):
    await _add_voice(factory, 1, "image", file_id="img-1")
    vision = FakeVision(error=VisionUnavailable("down"))
    ctx = _ctx(factory, vision=vision)

    await worker.process_voice(ctx, 1)

    assert await _tasks(factory) == []
    assert len(ctx["max_client"].sent) == 1
    assert "Не смог обработать" in ctx["max_client"].sent[0][2]
    assert '"status": "failed"' in ctx["redis"].data["voice:msg-1"]


async def test_image_too_large_fails(factory):
    await _add_voice(factory, 1, "image", file_id="img-1")
    max_client = FakeMaxClient({"img-1": b"x" * (worker.MAX_FILE_SIZE_BYTES + 1)})
    vision = FakeVision()
    ctx = _ctx(factory, max_client=max_client, vision=vision)

    await worker.process_voice(ctx, 1)

    assert await _tasks(factory) == []
    assert vision.calls == []
    assert '"status": "failed"' in ctx["redis"].data["voice:msg-1"]


async def test_document_pdf_finance_creates_task(factory):
    await _set_template(factory, "finance")
    await _add_voice(
        factory,
        1,
        "document",
        file_id="doc-1",
        original_filename="bill.pdf",
    )
    max_client = FakeMaxClient({"doc-1": b"pdf-bytes"})
    stt = CountingSTT()
    vision = FakeVision()
    document = FakeDocument("Счёт: цемент 3500 рублей")
    llm = FakeLLM(_finance_single())
    ctx = _ctx(
        factory,
        max_client=max_client,
        stt=stt,
        vision=vision,
        document=document,
        llm=llm,
    )

    await worker.process_voice(ctx, 1)

    tasks = await _tasks(factory)
    assert len(tasks) == 1
    assert tasks[0].template_type == "finance"
    assert tasks[0].title == "Расход: 3500 RUB"
    assert stt.calls == 0
    assert vision.calls == []
    assert document.calls == [(b"pdf-bytes", "bill.pdf", "application/octet-stream")]
    assert llm.calls == ["Счёт: цемент 3500 рублей"]


async def test_document_pdf_scan_falls_back_to_ocr(factory):
    await _set_template(factory, "finance")
    await _add_voice(
        factory,
        1,
        "document",
        file_id="doc-1",
        original_filename="scan.pdf",
    )
    max_client = FakeMaxClient({"doc-1": b"pdf-bytes"})

    # PdfTextProvider возвращает пустой текст → Fallback идёт в OCR
    mock_text_page = MagicMock()
    mock_text_page.extract_text.return_value = ""
    mock_reader = MagicMock()
    mock_reader.pages = [mock_text_page]

    mock_pix = MagicMock()
    mock_pix.tobytes.return_value = b"png"
    mock_pdf_page = MagicMock()
    mock_pdf_page.get_pixmap.return_value = mock_pix
    mock_doc = MagicMock()
    mock_doc.__iter__ = MagicMock(return_value=iter([mock_pdf_page]))

    vision = FakeVision("OCR: чек 3500 рублей")
    document = FallbackDocumentProvider(vision)
    ctx = _ctx(
        factory,
        max_client=max_client,
        vision=vision,
        document=document,
        llm=FakeLLM(_finance_single()),
    )

    with (
        patch("pypdf.PdfReader", return_value=mock_reader),
        patch("fitz.open", return_value=mock_doc),
    ):
        await worker.process_voice(ctx, 1)

    tasks = await _tasks(factory)
    assert len(tasks) == 1
    assert tasks[0].title == "Расход: 3500 RUB"
    assert len(vision.calls) == 1


async def test_document_xlsx_finance_creates_task(factory):
    await _set_template(factory, "finance")
    await _add_voice(
        factory,
        1,
        "document",
        file_id="doc-1",
        original_filename="report.xlsx",
    )
    document = FakeDocument("### Sheet: Доходы\nРасход | 3500")
    llm = StubLLMClient()
    ctx = _ctx(
        factory,
        max_client=FakeMaxClient({"doc-1": b"xlsx-bytes"}),
        document=document,
        llm=llm,
    )

    await worker.process_voice(ctx, 1)

    tasks = await _tasks(factory)
    assert len(tasks) == 1
    assert tasks[0].template_type == "task_finance"
    assert len(tasks[0].extracted_data["items"]) == 2
    assert document.calls[0][1] == "report.xlsx"


async def test_document_xls_unsupported(factory):
    await _add_voice(
        factory,
        1,
        "document",
        file_id="doc-1",
        original_filename="old.XLS",
    )
    max_client = FakeMaxClient({"doc-1": b"xls-bytes"})
    document = FakeDocument()
    ctx = _ctx(factory, max_client=max_client, document=document)

    await worker.process_voice(ctx, 1)

    assert await _tasks(factory) == []
    assert document.calls == []
    assert max_client.file_calls == []
    assert len(ctx["max_client"].sent) == 1
    assert ctx["max_client"].sent[0][2] == worker.MSG_XLS_UNSUPPORTED
    assert '"status": "failed"' in ctx["redis"].data["voice:msg-1"]


async def test_document_unavailable_fails(factory):
    await _add_voice(
        factory,
        1,
        "document",
        file_id="doc-1",
        original_filename="broken.pdf",
    )
    document = FakeDocument(error=DocumentUnavailable("broken"))
    ctx = _ctx(factory, document=document)

    await worker.process_voice(ctx, 1)

    assert await _tasks(factory) == []
    assert len(ctx["max_client"].sent) == 1
    assert "Не смог обработать" in ctx["max_client"].sent[0][2]
    assert '"status": "failed"' in ctx["redis"].data["voice:msg-1"]


async def test_document_too_large_fails(factory):
    await _add_voice(
        factory,
        1,
        "document",
        file_id="doc-1",
        original_filename="big.pdf",
    )
    max_client = FakeMaxClient({"doc-1": b"x" * (worker.MAX_DOCUMENT_SIZE_BYTES + 1)})
    document = FakeDocument()
    ctx = _ctx(factory, max_client=max_client, document=document)

    await worker.process_voice(ctx, 1)

    assert await _tasks(factory) == []
    assert document.calls == []
    assert '"status": "failed"' in ctx["redis"].data["voice:msg-1"]


async def test_empty_transcript_from_vision_fails(factory):
    await _add_voice(factory, 1, "image", file_id="img-1")
    vision = FakeVision("   ")
    ctx = _ctx(factory, vision=vision)

    await worker.process_voice(ctx, 1)

    assert await _tasks(factory) == []
    assert len(ctx["max_client"].sent) == 1
    assert "Не смог обработать" in ctx["max_client"].sent[0][2]
    assert '"status": "failed"' in ctx["redis"].data["voice:msg-1"]
    async with factory() as session:
        voice = await session.get(VoiceMessage, 1)
        assert voice.transcript is None


async def test_empty_transcript_from_document_fails(factory):
    await _add_voice(
        factory,
        1,
        "document",
        file_id="doc-1",
        original_filename="empty.txt",
    )
    document = FakeDocument("")
    ctx = _ctx(factory, document=document)

    await worker.process_voice(ctx, 1)

    assert await _tasks(factory) == []
    assert "Не смог обработать" in ctx["max_client"].sent[0][2]
    assert '"status": "failed"' in ctx["redis"].data["voice:msg-1"]


async def test_voice_regression(factory):
    await _add_voice(factory, 1, "voice", file_id="tok-1")
    stt = CountingSTT("голосовой транскрипт")
    ctx = _ctx(
        factory,
        stt=stt,
        llm=FakeLLM(_task_extraction()),
    )

    await worker.process_voice(ctx, 1)

    tasks = await _tasks(factory)
    assert len(tasks) == 1
    assert stt.calls == 1
    assert "Задача создана" in ctx["max_client"].sent[0][2]


async def test_voice_downloads_by_file_url(factory):
    await _add_voice(
        factory,
        1,
        "voice",
        file_id="tok-1",
        file_url="https://cdn.max.ru/f/1",
    )
    max_client = FakeMaxClient({"https://cdn.max.ru/f/1": b"audio"})
    ctx = _ctx(
        factory,
        max_client=max_client,
        stt=CountingSTT("транскрипт"),
        llm=FakeLLM(_task_extraction()),
    )

    await worker.process_voice(ctx, 1)

    assert max_client.file_calls == [("bot-token", "https://cdn.max.ru/f/1")]
    assert len(await _tasks(factory)) == 1


async def test_idempotency_text_image_document(factory):
    await _add_voice(factory, 1, "text", text_content="текст")
    await _add_voice(factory, 2, "image", file_id="img-2")
    await _add_voice(
        factory,
        3,
        "document",
        file_id="doc-3",
        original_filename="a.txt",
    )
    max_client = FakeMaxClient({"img-2": b"img", "doc-3": b"doc"})
    ctx = _ctx(
        factory,
        max_client=max_client,
        vision=FakeVision("vision"),
        document=FakeDocument("document"),
        llm=FakeLLM(_task_extraction()),
    )

    for voice_id in (1, 2, 3):
        await worker.process_voice(ctx, voice_id)
        await worker.process_voice(ctx, voice_id)

    tasks = await _tasks(factory)
    assert len(tasks) == 3
    assert len(ctx["max_client"].sent) == 3


async def test_vision_stub_text_used(factory):
    await _add_voice(factory, 1, "image", file_id="img-1")
    vision = VisionStubProvider()
    llm = FakeLLM(_task_extraction())
    ctx = _ctx(factory, vision=vision, llm=llm)

    await worker.process_voice(ctx, 1)

    assert llm.calls == [STUB_IMAGE_TEXT]
    assert len(await _tasks(factory)) == 1
