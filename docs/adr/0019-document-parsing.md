# ADR-0019: Парсинг документов (PDF, DOCX, TXT, CSV, XLSX)

- **Статус:** Accepted
- **Дата:** 2026-12-19
- **Связанные:** [ADR-0017](0017-multi-media-input.md), [ADR-0006](0006-stt-provider-abstraction.md), [../guides/how-media-and-finance-work.md](../guides/how-media-and-finance-work.md)

## Контекст

Чеки, счета, акты и отчёты могут приходить в MAX документами: PDF (с
текстовым слоем или сканом), DOCX, TXT, CSV, XLSX. Некоторые клиенты
выгружают отчёты из 1С/Excel в XLSX; старый `.xls` встречается редко.
Сканы PDF не содержат текстового слоя и требуют OCR через vision
(GigaChat Vision или tesseract).

Нужен единый интерфейс, который воркер вызывает так же, как `STTProvider`:
`extract_text(bytes, filename, mime) -> str`, с fallback-маршрутизацией по
формату и понятной ошибкой `DocumentUnavailable` (не retryable).

## Решение

### Интерфейс (`services/document.py`)

- `DocumentProvider` (ABC): `async def extract_text(file_bytes: bytes,
  filename: str, mime: str) -> str`.
- `DocumentUnavailable` — все провайдеры недоступны / формат не поддерживается
  (не retryable).
- Реализации:
  - `PdfTextProvider` — `pypdf`, склейка текста страниц через `"\n\n"`;
    короткий текст **не** бросает `DocumentUnavailable` (это решает
    `FallbackDocumentProvider`);
  - `PdfOcrProvider(vision_provider)` — `PyMuPDF` (`fitz`) рендерит страницы
    в PNG (`dpi=150`), лимит 10 страниц, текст извлекает переданный через
    конструктор `vision_provider`; пустой результат → `DocumentUnavailable`;
    `VisionUnavailable` пробрасывается как есть;
  - `DocxProvider` — `python-docx`: `paragraphs` + `tables` (строки таблиц
    через `" | "`);
  - `TxtProvider` — `utf-8` с `errors="replace"`, пусто → `DocumentUnavailable`;
    используется и для CSV;
  - `XlsxProvider` — `openpyxl` с `data_only=True` (значения, не формулы) и
    `read_only=True`; лимиты `MAX_SHEETS = 5`, `MAX_ROWS = 500`,
    `MAX_COLS = 50`; формат вывода `### Sheet: <name>` + строки `col | col`;
    обрезка помечается `[...truncated: N rows omitted]` /
    `[...truncated: N sheets omitted]`; пустые листы пропускаются, файл без
    данных → `DocumentUnavailable`;
  - `StubDocumentProvider` — детерминированный `STUB_DOCUMENT_TEXT`;
  - `FallbackDocumentProvider(vision_provider)` — маршрутизация по
    расширению из `filename`, при пустом `filename` — по `mime`:
    - `pdf` → `PdfTextProvider`; если `len(text.strip()) < 50` →
      `PdfOcrProvider`;
    - `docx` → `DocxProvider`;
    - `txt` / `csv` → `TxtProvider`;
    - `xlsx` → `XlsxProvider`;
    - `xls` → `DocumentUnavailable("XLS is not supported, please convert to
      XLSX")`;
    - неизвестный формат → `DocumentUnavailable`.
- `get_document_provider(vision_provider=None)` по
  `settings.document_provider` (`auto` | `pdf` | `docx` | `txt` | `xlsx` |
  `stub`; неизвестное → warning + `StubDocumentProvider`). Принудительный
  выбор (`pdf`, `docx`, `txt`, `xlsx`) — **только провайдер без fallback**;
  `auto` — `FallbackDocumentProvider`.
- Лимит размера документа 20 MB (`MAX_DOCUMENT_SIZE_BYTES` в webhook и
  worker), в `deploy/Dockerfile` добавлены `tesseract-ocr`, `tesseract-ocr-rus`,
  `tesseract-ocr-eng`, `libgl1`, `libglib2.0-0`; в `requirements.txt` —
  `pypdf`, `python-docx`, `PyMuPDF`, `openpyxl`.

### Воркер (`worker.py`)

- `document` → `.xls` по `original_filename` → `MSG_XLS_UNSUPPORTED`
  («XLS не поддерживается, пришлите файл в формате XLSX»), статус `failed`,
  без скачивания и без вызова провайдера;
- иначе `get_file` → лимит 20 MB → `retry_async(document_provider.extract_text(
  bytes, filename, "application/octet-stream"))` → `transcript`;
  `DocumentUnavailable` → статус `failed` + `MSG_RETRY`.

## Последствия

### Положительные

- Один интерфейс для всех документов: новый формат — новый провайдер плюс
  ветка в `FallbackDocumentProvider`.
- PDF-сканы работают через OCR (GigaChat Vision или локальный tesseract),
  а не падают молча.
- XLSX — реальный кейс (выгрузки из 1С/Excel): читается `openpyxl` без
  pandas.
- Vision в `PdfOcrProvider` внедряется через конструктор — в тестах легко
  подменить.

### Отрицательные

- `PyMuPDF` тянет нативные зависимости, образ вырос (~1.3 GB), хотя основной
  вклад — tesseract и языковые пакеты.
- Картинки внутри DOCX игнорируются: `python-docx` берёт только `paragraphs`
  и `tables`.
- XLS осознанно не поддерживается (см. альтернативу D).
- Лимиты XLSX 5×500×50 обрезают большие файлы: для контекста LLM это
  осознанный компромисс, но точные суммы за пределами лимита не попадут в
  модель.
- `fitz` (`PyMuPDF`) выдаёт deprecation warning «The `fitz` API is
  deprecated, use `import pymupdf`» — не блокер, миграция на `pymupdf`
  отложена.

### Нейтральные

- `TxtProvider` используется и для CSV — для LLM CSV это просто текст.
- Расширение определяется по `filename`, при пустом имени — по `mime`;
  в MAX `filename` может отсутствовать, тогда маршрут по mime может дать
  «Unknown document format» → `MSG_RETRY`.

## Рассмотренные альтернативы

### Альтернатива A: только vision для всего (PDF-рендер → vision, DOCX → картинка, XLSX → картинка)
- Плюсы: один провайдер на все форматы.
- Минусы: дорого по токенам, медленно, XLSX-картинка нечитаема для точных
  сумм.
- Почему отклонена: точность и стоимость.

### Альтернатива B: только pypdf / python-docx / openpyxl без OCR
- Плюсы: быстро и дёшево.
- Минусы: PDF-сканы не работают, а клиенты присылают именно фото-сканы.
- Почему отклонена: теряется ключевой кейс «скан чека/счёта».

### Альтернатива C: внешний OCR-сервис (Google Vision, OCR.space и т.п.)
- Плюсы: качество OCR.
- Минусы: внешняя зависимость, стоимость, приватность документов.
- Почему отклонена: для MVP — GigaChat Vision + локальный tesseract.

### Альтернатива D: XLS через `xlrd`
- Плюсы: старый формат работает.
- Минусы: `xlrd` заброшен, тянет legacy-зависимость, формат встречается
  редко.
- Почему отклонена: осознанно — конвертируйте в XLSX; пользователю
  возвращается понятное сообщение.

### Альтернатива E: `pandas` для Excel
- Плюсы: быстро написать.
- Минусы: тяжёлая зависимость ради одной функции, лишние нативные пакеты.
- Почему отклонена: достаточно `openpyxl`.

## Ссылки и связанные документы

- Код: [`services/document.py`](../../services/document.py),
  [`services/vision.py`](../../services/vision.py),
  [`worker.py`](../../worker.py),
  [`config.py`](../../config.py),
  [`requirements.txt`](../../requirements.txt),
  [`deploy/Dockerfile`](../../deploy/Dockerfile)
- Guide: [../guides/how-media-and-finance-work.md](../guides/how-media-and-finance-work.md)
- Связанные ADR: [ADR-0017](0017-multi-media-input.md),
  [ADR-0006](0006-stt-provider-abstraction.md)
