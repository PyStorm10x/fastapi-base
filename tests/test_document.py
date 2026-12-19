"""Tests for document parsing providers."""

import asyncio
from io import BytesIO
from unittest.mock import MagicMock, patch

import pytest

from config import settings
from services.document import (
    STUB_DOCUMENT_TEXT,
    DocumentProvider,
    DocumentUnavailable,
    DocxProvider,
    FallbackDocumentProvider,
    PdfOcrProvider,
    PdfTextProvider,
    StubDocumentProvider,
    TxtProvider,
    XlsxProvider,
    get_document_provider,
)
from services.retry import is_retryable


class FakeVisionProvider:
    """Мок VisionProvider для тестов."""

    def __init__(self, text: str = "OCR text"):
        self._text = text
        self.calls = 0

    async def extract_text(self, image_bytes: bytes, mime: str) -> str:
        self.calls += 1
        return self._text


class FailingDocument(DocumentProvider):
    async def extract_text(
        self, file_bytes: bytes, filename: str, mime: str
    ) -> str:
        raise DocumentUnavailable("failed")


class WorkingDocument(DocumentProvider):
    async def extract_text(
        self, file_bytes: bytes, filename: str, mime: str
    ) -> str:
        return "secondary text"


def test_stub_document_provider():
    provider = StubDocumentProvider()
    text = asyncio.run(provider.extract_text(b"x", "test.pdf", ""))
    assert text == STUB_DOCUMENT_TEXT


def test_stub_document_provider_custom_text():
    provider = StubDocumentProvider("custom")
    text = asyncio.run(provider.extract_text(b"x", "test.pdf", ""))
    assert text == "custom"


def test_document_unavailable_not_retryable():
    exc = DocumentUnavailable("all down")
    assert not is_retryable(exc)


def test_txt_provider_utf8():
    provider = TxtProvider()
    text = asyncio.run(
        provider.extract_text("Привет мир".encode(), "test.txt", "")
    )
    assert text == "Привет мир"


def test_txt_provider_empty():
    provider = TxtProvider()
    with pytest.raises(DocumentUnavailable):
        asyncio.run(provider.extract_text(b"   ", "test.txt", ""))


def test_txt_provider_broken_encoding():
    provider = TxtProvider()
    # Битая кодировка → decode с errors="replace"
    text = asyncio.run(
        provider.extract_text(b"\xff\xfe", "test.txt", "")
    )
    assert isinstance(text, str)


def test_pdf_text_provider_mock():
    """PdfTextProvider с моком pypdf."""
    mock_page1 = MagicMock()
    mock_page1.extract_text.return_value = "Страница 1"
    mock_page2 = MagicMock()
    mock_page2.extract_text.return_value = "Страница 2"

    mock_reader = MagicMock()
    mock_reader.pages = [mock_page1, mock_page2]

    with patch("pypdf.PdfReader", return_value=mock_reader):
        provider = PdfTextProvider()
        text = asyncio.run(
            provider.extract_text(b"fake-pdf", "test.pdf", "")
        )
        assert "Страница 1" in text
        assert "Страница 2" in text


def test_pdf_text_provider_broken():
    """Битый PDF → DocumentUnavailable."""
    with patch("pypdf.PdfReader", side_effect=Exception("broken")):
        provider = PdfTextProvider()
        with pytest.raises(DocumentUnavailable):
            asyncio.run(provider.extract_text(b"broken", "test.pdf", ""))


def test_pdf_ocr_provider_mock():
    """PdfOcrProvider с моком fitz и vision."""
    mock_pix = MagicMock()
    mock_pix.tobytes.return_value = b"png-bytes"

    mock_page = MagicMock()
    mock_page.get_pixmap.return_value = mock_pix

    mock_doc = MagicMock()
    mock_doc.__iter__ = MagicMock(return_value=iter([mock_page]))

    vision = FakeVisionProvider("OCR результат")

    with patch("fitz.open", return_value=mock_doc):
        provider = PdfOcrProvider(vision)
        text = asyncio.run(
            provider.extract_text(b"fake-pdf", "test.pdf", "")
        )
        assert text == "OCR результат"
        assert vision.calls == 1


def test_pdf_ocr_provider_empty():
    """Все страницы пусты → DocumentUnavailable."""
    mock_pix = MagicMock()
    mock_pix.tobytes.return_value = b"png-bytes"

    mock_page = MagicMock()
    mock_page.get_pixmap.return_value = mock_pix

    mock_doc = MagicMock()
    mock_doc.__iter__ = MagicMock(return_value=iter([mock_page]))

    vision = FakeVisionProvider("")  # Пустой ответ

    with patch("fitz.open", return_value=mock_doc):
        provider = PdfOcrProvider(vision)
        with pytest.raises(DocumentUnavailable):
            asyncio.run(provider.extract_text(b"fake-pdf", "test.pdf", ""))


def test_docx_provider_mock():
    """DocxProvider с моком python-docx."""
    mock_para = MagicMock()
    mock_para.text = "Абзац 1"

    mock_doc = MagicMock()
    mock_doc.paragraphs = [mock_para]
    mock_doc.tables = []

    with patch("docx.Document", return_value=mock_doc):
        provider = DocxProvider()
        text = asyncio.run(
            provider.extract_text(b"fake-docx", "test.docx", "")
        )
        assert "Абзац 1" in text


def test_docx_provider_with_table():
    """DocxProvider с таблицей."""
    mock_cell1 = MagicMock()
    mock_cell1.text = "Ячейка 1"
    mock_cell2 = MagicMock()
    mock_cell2.text = "Ячейка 2"

    mock_row = MagicMock()
    mock_row.cells = [mock_cell1, mock_cell2]

    mock_table = MagicMock()
    mock_table.rows = [mock_row]

    mock_doc = MagicMock()
    mock_doc.paragraphs = []
    mock_doc.tables = [mock_table]

    with patch("docx.Document", return_value=mock_doc):
        provider = DocxProvider()
        text = asyncio.run(
            provider.extract_text(b"fake-docx", "test.docx", "")
        )
        assert "Ячейка 1 | Ячейка 2" in text


def test_xlsx_provider_with_data():
    """XlsxProvider с реальными данными через openpyxl."""
    from openpyxl import Workbook

    wb = Workbook()
    ws1 = wb.active
    ws1.title = "Расходы"
    ws1.append(["Товар", "Сумма"])
    ws1.append(["Цемент", 3500])
    ws1.append(["Песок", 1500])

    ws2 = wb.create_sheet("Доходы")
    ws2.append(["Клиент", "Сумма"])
    ws2.append(["ООО Ромашка", 50000])

    buf = BytesIO()
    wb.save(buf)
    wb.close()

    provider = XlsxProvider()
    text = asyncio.run(
        provider.extract_text(buf.getvalue(), "test.xlsx", "")
    )
    assert "### Sheet: Расходы" in text
    assert "### Sheet: Доходы" in text
    assert "Товар | Сумма" in text
    assert "Цемент | 3500" in text


def test_xlsx_provider_empty():
    """XLSX только с заголовками листов (без данных) → DocumentUnavailable."""
    from openpyxl import Workbook

    wb = Workbook()
    # Оставляем один пустой лист с заголовком "Sheet"
    # (по умолчанию openpyxl создаёт лист с одним пустым Cell)
    buf = BytesIO()
    wb.save(buf)
    wb.close()

    provider = XlsxProvider()
    with pytest.raises(DocumentUnavailable):
        asyncio.run(provider.extract_text(buf.getvalue(), "empty.xlsx", ""))


def test_xlsx_provider_broken():
    """Битый XLSX → DocumentUnavailable."""
    provider = XlsxProvider()
    with pytest.raises(DocumentUnavailable):
        asyncio.run(
            provider.extract_text(b"not-xlsx", "broken.xlsx", "")
        )


def test_xlsx_provider_limits():
    """Лимиты: 5 листов, 500 строк, 50 колонок."""
    from openpyxl import Workbook

    wb = Workbook()
    # 6 листов → должно быть обрезано до 5
    for i in range(6):
        if i == 0:
            ws = wb.active
            ws.title = f"Sheet{i}"
        else:
            ws = wb.create_sheet(f"Sheet{i}")
        ws.append([f"Col{j}" for j in range(60)])  # 60 колонок
        ws.append([f"Val{j}" for j in range(60)])

    buf = BytesIO()
    wb.save(buf)
    wb.close()

    provider = XlsxProvider()
    text = asyncio.run(
        provider.extract_text(buf.getvalue(), "limits.xlsx", "")
    )
    # Проверяем, что обрезка произошла
    assert "truncated" in text.lower() or "omitted" in text.lower()


def test_fallback_document_provider_pdf_with_text():
    """PDF с текстом → PdfTextProvider, OCR не вызывается."""
    mock_page = MagicMock()
    mock_page.extract_text.return_value = "D" * 100  # > 50 символов

    mock_reader = MagicMock()
    mock_reader.pages = [mock_page]

    vision = FakeVisionProvider()

    with patch("pypdf.PdfReader", return_value=mock_reader):
        provider = FallbackDocumentProvider(vision)
        text = asyncio.run(
            provider.extract_text(b"fake-pdf", "test.pdf", "")
        )
        assert len(text) >= 50
        assert vision.calls == 0  # OCR не вызван


def test_fallback_document_provider_pdf_with_ocr():
    """PDF с пустым текстом → PdfOcrProvider → vision вызван."""
    mock_page = MagicMock()
    mock_page.extract_text.return_value = ""  # Пустой текст

    mock_reader = MagicMock()
    mock_reader.pages = [mock_page]

    mock_pix = MagicMock()
    mock_pix.tobytes.return_value = b"png"

    mock_pdf_page = MagicMock()
    mock_pdf_page.get_pixmap.return_value = mock_pix

    mock_doc = MagicMock()
    mock_doc.__iter__ = MagicMock(return_value=iter([mock_pdf_page]))

    vision = FakeVisionProvider("OCR текст")

    with (
        patch("pypdf.PdfReader", return_value=mock_reader),
        patch("fitz.open", return_value=mock_doc),
    ):
        provider = FallbackDocumentProvider(vision)
        text = asyncio.run(
            provider.extract_text(b"fake-pdf", "test.pdf", "")
        )
        assert text == "OCR текст"
        assert vision.calls == 1


def test_fallback_document_provider_xls():
    """XLS → DocumentUnavailable."""
    vision = FakeVisionProvider()
    provider = FallbackDocumentProvider(vision)
    with pytest.raises(DocumentUnavailable):
        asyncio.run(provider.extract_text(b"x", "test.xls", ""))


def test_fallback_document_provider_unknown():
    """Неизвестное расширение → DocumentUnavailable."""
    vision = FakeVisionProvider()
    provider = FallbackDocumentProvider(vision)
    with pytest.raises(DocumentUnavailable):
        asyncio.run(provider.extract_text(b"x", "test.exe", ""))


def test_fallback_document_provider_mime_pdf():
    """filename пуст, mime=application/pdf → pdf-ветка."""
    mock_page = MagicMock()
    mock_page.extract_text.return_value = "D" * 100

    mock_reader = MagicMock()
    mock_reader.pages = [mock_page]

    with patch("pypdf.PdfReader", return_value=mock_reader):
        provider = FallbackDocumentProvider(FakeVisionProvider())
        text = asyncio.run(
            provider.extract_text(b"x", "", "application/pdf")
        )
        assert len(text) >= 50


def test_fallback_document_provider_mime_txt():
    """filename пуст, mime=text/plain → txt-ветка."""
    provider = FallbackDocumentProvider(FakeVisionProvider())
    text = asyncio.run(
        provider.extract_text(b"Hello", "", "text/plain")
    )
    assert text == "Hello"


def test_fallback_document_provider_no_filename_no_mime():
    """filename пуст и mime пуст → DocumentUnavailable."""
    provider = FallbackDocumentProvider(FakeVisionProvider())
    with pytest.raises(DocumentUnavailable):
        asyncio.run(provider.extract_text(b"x", "", ""))


def test_get_document_provider_stub():
    settings.document_provider = "stub"
    provider = get_document_provider()
    assert isinstance(provider, StubDocumentProvider)


def test_get_document_provider_auto():
    settings.document_provider = "auto"
    provider = get_document_provider(vision_provider=FakeVisionProvider())
    assert isinstance(provider, FallbackDocumentProvider)


def test_get_document_provider_pdf():
    settings.document_provider = "pdf"
    provider = get_document_provider()
    assert isinstance(provider, PdfTextProvider)


def test_get_document_provider_docx():
    settings.document_provider = "docx"
    provider = get_document_provider()
    assert isinstance(provider, DocxProvider)


def test_get_document_provider_txt():
    settings.document_provider = "txt"
    provider = get_document_provider()
    assert isinstance(provider, TxtProvider)


def test_get_document_provider_xlsx():
    settings.document_provider = "xlsx"
    provider = get_document_provider()
    assert isinstance(provider, XlsxProvider)


def test_get_document_provider_unknown(caplog):
    import logging

    caplog.set_level(logging.WARNING)
    settings.document_provider = "unknown_provider"
    provider = get_document_provider()
    assert isinstance(provider, StubDocumentProvider)
    assert "Unknown DOCUMENT_PROVIDER" in caplog.text
