"""Document parsing providers for PDF, DOCX, TXT, CSV, XLSX."""

import asyncio
import logging
from abc import ABC, abstractmethod
from io import BytesIO
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from services.vision import VisionProvider

logger = logging.getLogger(__name__)

STUB_DOCUMENT_TEXT = "Чек: Леруа, цемент 5 мешков, 3500 рублей, наличные, 2026-12-15"


def _render_page(page) -> bytes:
    """Рендер страницы PDF в PNG. Блокирующая работа — вызывается
    через asyncio.to_thread."""
    pix = page.get_pixmap(dpi=150)
    return pix.tobytes("png")


class DocumentUnavailable(Exception):
    """Все Document-провайдеры недоступны (не retryable)."""


class DocumentProvider(ABC):
    @abstractmethod
    async def extract_text(
        self, file_bytes: bytes, filename: str, mime: str
    ) -> str: ...


class PdfTextProvider(DocumentProvider):
    """Извлечение текста из PDF через pypdf."""

    async def extract_text(self, file_bytes: bytes, filename: str, mime: str) -> str:
        try:
            from pypdf import PdfReader
        except ImportError as exc:
            raise DocumentUnavailable("pypdf not installed") from exc

        def _parse() -> str:
            reader = PdfReader(BytesIO(file_bytes))
            pages = []
            for page in reader.pages:
                text = page.extract_text() or ""
                pages.append(text)
            return "\n\n".join(pages)

        try:
            return await asyncio.to_thread(_parse)
        except Exception as exc:
            raise DocumentUnavailable("PDF parsing failed") from exc


class PdfOcrProvider(DocumentProvider):
    """OCR для PDF через PyMuPDF + VisionProvider.

    Рендерит страницы PDF в изображения и извлекает текст через
    vision_provider. Лимит: 10 страниц.
    """

    MAX_PAGES = 10

    def __init__(self, vision_provider: "VisionProvider") -> None:
        self._vision = vision_provider

    async def extract_text(self, file_bytes: bytes, filename: str, mime: str) -> str:
        try:
            import fitz  # PyMuPDF
        except ImportError as exc:
            raise DocumentUnavailable("PyMuPDF not installed") from exc

        doc = None
        try:
            doc = fitz.open(stream=file_bytes, filetype="pdf")
            pages = []
            for i, page in enumerate(doc):
                if i >= self.MAX_PAGES:
                    break
                # Рендер страницы — блокирующая CPU-работа, выносим
                # в поток, чтобы не блокировать event loop воркера.
                img_bytes = await asyncio.to_thread(_render_page, page)
                text = await self._vision.extract_text(img_bytes, "image/png")
                pages.append(text)
        except Exception as exc:
            # GigaChatUnavailable/GigaChatAuthError несут retryable и
            # status_code: пробрасываем как есть, чтобы retry_async
            # отработал, а не получал DocumentUnavailable.
            if getattr(exc, "retryable", False) or hasattr(exc, "status_code"):
                raise
            raise DocumentUnavailable("PDF OCR failed") from exc
        finally:
            # close() в finally: иначе при падении на любой странице
            # документ PyMuPDF остаётся открытым.
            if doc is not None:
                try:
                    doc.close()
                except Exception as exc:  # noqa: BLE001
                    logger.warning("PDF close failed: %s", type(exc).__name__)

        result = "\n\n".join(pages)
        if not result.strip():
            raise DocumentUnavailable("PDF OCR returned empty text")
        return result


class DocxProvider(DocumentProvider):
    """Извлечение текста из DOCX через python-docx."""

    async def extract_text(self, file_bytes: bytes, filename: str, mime: str) -> str:
        try:
            from docx import Document
        except ImportError as exc:
            raise DocumentUnavailable("python-docx not installed") from exc

        def _parse() -> str:
            doc = Document(BytesIO(file_bytes))
            parts = []
            for para in doc.paragraphs:
                if para.text.strip():
                    parts.append(para.text)
            for table in doc.tables:
                for row in table.rows:
                    cells = [cell.text for cell in row.cells]
                    parts.append(" | ".join(cells))
            return "\n".join(parts)

        try:
            return await asyncio.to_thread(_parse)
        except Exception as exc:
            raise DocumentUnavailable("DOCX parsing failed") from exc


class TxtProvider(DocumentProvider):
    """Извлечение текста из TXT/CSV."""

    async def extract_text(self, file_bytes: bytes, filename: str, mime: str) -> str:
        try:
            text = file_bytes.decode("utf-8", errors="replace")
        except Exception as exc:
            raise DocumentUnavailable("Text decoding failed") from exc

        if not text.strip():
            raise DocumentUnavailable("Empty text file")
        return text


class XlsxProvider(DocumentProvider):
    """Извлечение текста из XLSX через openpyxl.

    Лимиты: 5 листов, 500 строк на лист, 50 колонок на лист.
    """

    MAX_SHEETS = 5
    MAX_ROWS = 500
    MAX_COLS = 50

    async def extract_text(self, file_bytes: bytes, filename: str, mime: str) -> str:
        try:
            from openpyxl import load_workbook
        except ImportError as exc:
            raise DocumentUnavailable("openpyxl not installed") from exc

        def _parse() -> str:
            try:
                wb = load_workbook(BytesIO(file_bytes), data_only=True, read_only=True)
            except Exception as exc:
                raise DocumentUnavailable("XLSX parsing failed") from exc

            sheet_texts = []
            sheets_omitted = 0
            try:
                for i, sheet_name in enumerate(wb.sheetnames):
                    if i >= self.MAX_SHEETS:
                        sheets_omitted = len(wb.sheetnames) - self.MAX_SHEETS
                        break
                    ws = wb[sheet_name]
                    rows_omitted = 0
                    row_texts = []
                    for row_idx, row in enumerate(ws.iter_rows()):
                        if row_idx >= self.MAX_ROWS:
                            # В read_only-режиме max_row может быть None,
                            # если лист не содержит сведений о dimensions.
                            total = ws.max_row
                            rows_omitted = (
                                max(total - self.MAX_ROWS, 0)
                                if isinstance(total, int)
                                else 0
                            )
                            break
                        cells = []
                        for col_idx, cell in enumerate(row):
                            if col_idx >= self.MAX_COLS:
                                break
                            val = cell.value
                            if val is not None and str(val).strip():
                                cells.append(str(val))
                        if cells:
                            row_texts.append(" | ".join(cells))
                    if not row_texts:
                        continue  # Лист без данных — пропускаем
                    sheet_lines = [
                        f"### Sheet: {sheet_name}",
                        *row_texts,
                    ]
                    if rows_omitted > 0:
                        sheet_lines.append(
                            f"[...truncated: {rows_omitted} rows omitted]"
                        )
                    sheet_texts.append("\n".join(sheet_lines))
            finally:
                # close() в finally: в read_only-режиме остаётся открытый
                # файловый хендл, если не закрыть явно.
                try:
                    wb.close()
                except Exception as exc:  # noqa: BLE001
                    logger.warning("XLSX close failed: %s", type(exc).__name__)

            if sheets_omitted > 0:
                sheet_texts.append(f"[...truncated: {sheets_omitted} sheets omitted]")

            result = "\n\n".join(sheet_texts)
            if not result.strip():
                raise DocumentUnavailable("XLSX returned empty text")
            return result

        return await asyncio.to_thread(_parse)


class StubDocumentProvider(DocumentProvider):
    """Детерминированный провайдер для тестов."""

    def __init__(self, text: str = STUB_DOCUMENT_TEXT) -> None:
        self._text = text

    async def extract_text(self, file_bytes: bytes, filename: str, mime: str) -> str:
        return self._text


class FallbackDocumentProvider(DocumentProvider):
    """Маршрутизация по расширению файла.

    - pdf → PdfTextProvider; если len(text) < 50 → PdfOcrProvider
    - docx → DocxProvider
    - txt, csv → TxtProvider
    - xlsx → XlsxProvider
    - xls → DocumentUnavailable (осознанно не поддерживается)
    - неизвестное → DocumentUnavailable
    """

    def __init__(self, vision_provider: "VisionProvider") -> None:
        self._vision = vision_provider

    async def extract_text(self, file_bytes: bytes, filename: str, mime: str) -> str:
        ext = self._get_extension(filename, mime)

        if ext == "pdf":
            return await self._handle_pdf(file_bytes, mime)
        if ext == "docx":
            provider = DocxProvider()
            return await provider.extract_text(file_bytes, filename, mime)
        if ext in ("txt", "csv"):
            provider = TxtProvider()
            return await provider.extract_text(file_bytes, filename, mime)
        if ext == "xlsx":
            provider = XlsxProvider()
            return await provider.extract_text(file_bytes, filename, mime)
        if ext == "xls":
            raise DocumentUnavailable("XLS is not supported, please convert to XLSX")
        raise DocumentUnavailable(f"Unknown document format: {ext}")

    def _get_extension(self, filename: str, mime: str) -> str:
        """Определить расширение по filename или mime."""
        if filename:
            # rfind, а не split(".")[-1]: иначе "archive.tar.gz" дало бы
            # "gz", а не "gz"-хвост мусора; для "bill.pdf" — "pdf".
            dot = filename.rfind(".")
            if dot >= 0:
                ext = filename[dot + 1 :].lower().strip()
                if ext:
                    return ext
        # Fallback по mime. Воркер передаёт "application/octet-stream",
        # поэтому он здесь бесполезен — но если mime конкретнее,
        # используем его.
        mime_map = {
            "application/pdf": "pdf",
            "application/vnd.openxmlformats-officedocument."
            "wordprocessingml.document": "docx",
            "text/plain": "txt",
            "text/csv": "csv",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "xlsx",
        }
        return mime_map.get(mime, "")

    async def _handle_pdf(self, file_bytes: bytes, mime: str) -> str:
        """PDF: сначала текст, если мало — OCR."""
        text_provider = PdfTextProvider()
        try:
            text = await text_provider.extract_text(file_bytes, "", mime)
            if len(text.strip()) >= 50:
                return text
        except DocumentUnavailable:
            pass

        # Пустой или короткий текст → OCR
        ocr_provider = PdfOcrProvider(self._vision)
        return await ocr_provider.extract_text(file_bytes, "", mime)


def get_document_provider(
    vision_provider: "VisionProvider | None" = None,
) -> DocumentProvider:
    """Возвращает провайдер по settings.document_provider."""
    from config import settings

    name = (settings.document_provider or "auto").lower()

    if name == "stub":
        return StubDocumentProvider()
    if name == "auto":
        if vision_provider is None:
            from services.vision import get_vision_provider

            vision_provider = get_vision_provider()
        return FallbackDocumentProvider(vision_provider)
    if name == "pdf":
        return PdfTextProvider()
    if name == "docx":
        return DocxProvider()
    if name == "txt":
        return TxtProvider()
    if name == "xlsx":
        return XlsxProvider()

    logger.warning("Unknown DOCUMENT_PROVIDER=%s, falling back to stub", name)
    return StubDocumentProvider()
