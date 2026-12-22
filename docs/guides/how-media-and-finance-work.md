# Как работают медиа-вход и финансы (voice, text, image, document)

## TL;DR

Продукт принимает голос, текст, изображения (чеки) и документы (PDF, DOCX,
TXT, CSV, XLSX). Один движок: webhook → ARQ → worker → (STT | `text_content`
| `VisionProvider` | `DocumentProvider`) → `transcript` → LLM по шаблону
пользователя → `Task` → портал. Шаблон `finance` — для доходов и расходов;
он хранит список операций (`items`) в одной задаче и показывает их таблицей в
портале.

## Проблема

Если бы каждый тип входа имел свой воркер, свою таблицу и свою LLM-обвязку,
то:

- идемпотентность (`max_message_id` UNIQUE, `tasks.voice_message_id` UNIQUE)
  пришлось бы реализовывать три-четыре раза;
- retry, статусы в Redis, ответ в MAX, WebSocket-события и портал
  дублировались бы для каждой ветки;
- новый тип входа (видео, аудио-файл, ещё один формат документа) требовал бы
  новой миграции и правок в нескольких местах.

Вместо этого все входы сводятся к одному `transcript` (строке), после чего
работает общий конвейер. Тип входа хранится в `voice_messages.message_type`,
а извлечение текста из медиа вынесено в абстракции `VisionProvider` и
`DocumentProvider`.

## Как устроено

### 1. Webhook (`max_integration/webhook.py`)

Webhook парсит `message.body` в таком порядке:

1. **Вложения** (`_extract_media`), приоритет при нескольких:
   `audio`/`voice` > `image`/`photo` > `document`/`file`.
   - `audio`/`voice` → `message_type="voice"`;
   - `image`/`photo` → `message_type="image"`, `file_id = payload.token or
     payload.url`, `file_url = payload.url`;
   - `document`/`file` → `message_type="document"`, `file_id = payload.token
     or payload.url`, `file_url = payload.url`, `original_filename` — первое
     непустое из `attachment.filename` (актуальный MAX `FileAttachment`),
     затем `payload.filename` / `name` / `title`, иначе `None`.
2. **Текст** (`body.text`) — только если вложений нет (текст уступает
   вложению). `message_type="text"`, `text_content = str(body.text)`,
   `file_id = None`.

Лимиты и валидация:

- `MAX_FILE_SIZE_BYTES = 10 MB` — для voice/image; `MAX_DOCUMENT_SIZE_BYTES
  = 20 MB` — для document; если `attachment.size` (или fallback
  `payload.size`) передан и превышает лимит → `200 ignored`
  (`reason=file_too_large`), иначе лимит проверяет воркер;
- `MAX_TEXT_LENGTH = 4096`: отсутствие `body.text` (вложений нет) → `200
  ignored` (`reason=no_supported_media`), пустая/пробельная строка или
  `> 4096` → `400`, чтобы MAX не ретраил;
- расширения документов `SUPPORTED_DOCUMENT_EXTENSIONS = {pdf, docx, txt,
  csv, xlsx, xls}`; известное неподдерживаемое расширение (`.exe`, `.zip`)
  → `200 ignored` (`reason=unsupported_document`); `.xls` webhook принимает,
  воркер отклоняет (см. ниже);
- идемпотентность не изменилась: `max_message_id` UNIQUE и
  `tasks.voice_message_id` UNIQUE.

### 2. `message_type` в `voice_messages`

Колонки (миграция `b8d4c6e2a1f3_add_message_type_and_document_fields.py`):

- `message_type: String(16)`, NOT NULL, `default='voice'` — `voice` | `text`
  | `image` | `document`;
- `text_content: Text`, nullable;
- `original_filename: String(255)`, nullable;
- `file_id` — nullable (у текста файла нет);
- `file_url: Text`, nullable — подписанная ссылка на медиа из `payload.url`
  (миграция `9c1e7f2a4b6d_add_file_url_to_voice_messages.py`).

### 3. Воркер (`worker.py::_process_voice`)

После проверки идемпотентности (`existing` → return) и получения
`bot_token`:

```python
if voice.message_type == "text":
    transcript = voice.text_content  # пустой → stage=text_empty → failed
elif voice.message_type == "image":
    file_bytes = await retry_async(
        lambda: max_client.get_file(bot_token, voice.file_url or voice.file_id)
    )
    # лимит 10 MB → vision_provider.extract_text(file_bytes, "image/jpeg")
elif voice.message_type == "document":
    if (voice.original_filename or "").lower().endswith(".xls"):
        # MSG_XLS_UNSUPPORTED, статус failed, без скачивания и без провайдера
    file_bytes = await retry_async(
        lambda: max_client.get_file(bot_token, voice.file_url or voice.file_id)
    )
    # лимит 20 MB → document_provider.extract_text(bytes, filename, "application/octet-stream")
else:  # voice (default) — существующий flow: get_file → STT
```

Дальше всё общее:

- защита от пустого `transcript` (`stage=transcript_empty` → `failed` +
  `MSG_RETRY`);
- `voice.transcript = transcript` + commit (для всех типов — аудит);
- выбор шаблона `user.extraction_template` → `get_template`;
- `retry_async(llm.extract(transcript, template))`;
- `map_to_task_fields` → `Task(template_type, extracted_data)`;
- ответ в MAX, статус в Redis, `PUBLISH ws:events`.

В `startup` в `ctx` добавлены `vision_provider` и `document_provider`
(передаются через DI; в тестах фикстура `fake_ctx` должна их содержать,
иначе `KeyError`).

### 4. `VisionProvider` (`services/vision.py`)

Абстракция по образцу `STTProvider`:

- `VisionProvider.extract_text(image_bytes, mime) -> str`;
- `GigaChatVisionProvider` — multimodal-запрос: content — список частей,
  image-часть формата
  `{"type": "image_url", "image_url": {"url": "data:<mime>;base64,..."}}`;
  возвращает **свободный текст** (OCR), извлечение структуры — следующим
  вызовом `llm.extract`. Два вызова, без `extract_with_image`;
- `TesseractProvider` — локальный OCR (`pytesseract`, `lang="rus+eng"`,
  fallback `eng`); системная зависимость `tesseract-ocr`;
- `StubProvider` — `STUB_IMAGE_TEXT`;
- `FallbackProvider` — primary → secondary (`auto` = GigaChat Vision →
  Tesseract);
- `VisionUnavailable` — не retryable;
- `get_vision_provider(http_client)` по `settings.vision_provider`
  (`stub` | `tesseract` | `gigachat` | `auto`; неизвестное → warning + stub).

### 5. `DocumentProvider` (`services/document.py`)

- `DocumentProvider.extract_text(file_bytes, filename, mime) -> str`;
- `PdfTextProvider` — `pypdf`, склейка страниц `"\n\n"`; короткий текст
  (или пустой) не бросает исключение — решает fallback;
- `PdfOcrProvider(vision_provider)` — `PyMuPDF` (`fitz`), `dpi=150`, лимит
  10 страниц, vision через конструктор; пустой результат →
  `DocumentUnavailable`;
- `DocxProvider` — `python-docx`: `paragraphs` + таблицы через `" | "`;
- `TxtProvider` — `utf-8` с `errors="replace"`, используется и для CSV;
- `XlsxProvider` — `openpyxl`, `data_only=True` (значения, не формулы),
  `read_only=True`; лимиты `MAX_SHEETS=5`, `MAX_ROWS=500`, `MAX_COLS=50`;
  формат `### Sheet: <name>` + `col | col`, пометки
  `[...truncated: N rows omitted]` / `[...truncated: N sheets omitted]`;
  пустые листы пропускаются; файл без данных → `DocumentUnavailable`;
- `StubDocumentProvider` — `STUB_DOCUMENT_TEXT`;
- `FallbackDocumentProvider(vision_provider)` — маршрутизация:
  - по `filename` (расширение), при пустом `filename` — по `mime`;
  - `pdf` → текст через `PdfTextProvider`; если `< 50` символов → `PdfOcrProvider`;
  - `xls` → `DocumentUnavailable` («XLS is not supported, please convert to XLSX»);
  - неизвестный формат → `DocumentUnavailable`;
- `get_document_provider(vision_provider=None)` по
  `settings.document_provider` (`auto` | `pdf` | `docx` | `txt` | `xlsx` |
  `stub`; неизвестное → warning + stub). Принудительный выбор формата —
  только провайдер без fallback; `auto` — `FallbackDocumentProvider`.

### 6. Шаблон `task_finance` ([ADR-0018](../adr/0018-finance-extraction.md))

Для пользователя «Задачи» и «Финансы» объединены в один шаблон
`task_finance` (по умолчанию): не нужно переключать шаблон, чтобы скинуть
чек, выписку, перевод или обычную задачу.

- `TaskFinanceExtraction(title, description, due_at, assignee, items,
  raw_notes)` с `extra="forbid"`: `title/description/due_at/assignee` —
  обязательные, но nullable (strict-схема GigaChat), `items` — список
  операций (может быть пустым);
- `FinanceExtraction(items: list[FinanceItem], raw_notes)` и `FinanceItem`
  остаются в реестре (скрыты из выбора в настройках) для старых задач;
- `FinanceItem`: `entry_type` (`income` | `expense`), `amount`, `currency`
  (`"RUB"`), `category`, `description`, `occurred_at`, `vendor`,
  `payment_method` (`cash` | `card` | `transfer` | `unknown`);
- одна запись `Task` с `items` (не отдельные задачи на каждую операцию);
  одинаковые операции в одном извлечении дедуплицируются
  (`_dedupe_finance_items` по `entry_type/amount/currency/category/vendor/
  occurred_at.date()`);
- маппинг (`services/extraction_mapping.py::_map_task_finance`): есть
  `title` → задача + `finance_title`; только `items` → запись `finance`
  («Доход: 3500 RUB» / «Расход: 3500 RUB» / «Финансы: N операций»); ничего
  не распознано → «Не удалось распознать задачу»;
- повторный чек: `_find_duplicate_task` в `worker.py` ищет задачу того же
  пользователя с тем же `file_id` (до скачивания для image/document) или тем
  же `transcript` (после OCR/извлечения); при дубле задача не создаётся, в
  чат уходит «Этот чек уже учтён — дубль не создаю.»;
- ответ в MAX — `finance_title` / «Задача создана: ...» (или оба через `; `);
- в портале — вкладка «Финансы» с таблицей `Тип | Сумма | Валюта | Категория |
  Контрагент | Дата`, кнопкой редактирования строки
  (`PATCH /tasks/{task_id}/finance/{item_index}`, частично — поля
  `FinanceItemUpdate`) и кнопкой удаления
  (`DELETE /tasks/{task_id}/finance/{item_index}`); во вкладке «Задачи»
  финансовые операции не показываются.

### 7. Портал (`templates/tasks_items.html`)

Внутри `<details>` «Дополнительные поля»:

- если `task.extracted_data` содержит непустой `items` — таблица finance
  items (тип `income`/`expense` → «Доход»/«Расход», дата `occurred_at[:10]`);
  остальные ключи (`raw_notes`) — key-value таблицей под ней;
- если `items` пуст или ключа нет — прежний key-value рендер (task,
  crm_activity, field_report, shift_handover работают как раньше);
- `task.extracted_data is None` — блок не рендерится.

## Где в коде

| Файл | Что делает |
|---|---|
| `max_integration/webhook.py` | Парсинг text/image/document, приоритет вложений, лимиты 10/20 MB, валидация расширений, `stage=ignored` |
| `max_integration/models.py` | `VoiceMessage`: `message_type`, `text_content`, `original_filename`, nullable `file_id` |
| `worker.py` | Ветвление по `message_type`, `MSG_XLS_UNSUPPORTED`, `MAX_DOCUMENT_SIZE_BYTES`, `ctx["vision_provider"]`/`ctx["document_provider"]`, пустой transcript |
| `services/vision.py` | `VisionProvider`, `GigaChatVisionProvider`, `TesseractProvider`, `StubProvider`, `FallbackProvider`, `VisionUnavailable`, `get_vision_provider` |
| `services/document.py` | `DocumentProvider`, `PdfTextProvider`, `PdfOcrProvider`, `DocxProvider`, `TxtProvider`, `XlsxProvider`, `StubDocumentProvider`, `FallbackDocumentProvider`, `DocumentUnavailable`, `get_document_provider` |
| `services/gigachat_auth.py` | Общий OAuth-хелпер GigaChat (`get_access_token`) |
| `services/extraction_templates.py` | `FinanceItem`, `FinanceExtraction`, `TaskFinanceExtraction`, `TEMPLATES["task_finance"]`, дедупликация `_dedupe_finance_items` |
| `services/extraction_mapping.py` | `_map_finance`, `_map_task_finance`, `_pluralize_operations` |
| `services/llm.py` | `_stub_finance`, `_stub_task_finance` (детерминированные модели) |
| `worker.py` | `_find_duplicate_task`, `MSG_DUPLICATE_FILE`, ветка ответа `task_finance` |
| `tasks_app/services.py` | `delete_finance_item` (удаление операции, пересчёт/удаление записи), `update_finance_item` (частичное редактирование операции) |
| `static/js/portal.js` | Вкладка «Финансы», редактирование и удаление строки, фильтрация финансов из «Задач» |
| `config.py` | `vision_provider` (по умолчанию `stub`), `document_provider` (по умолчанию `auto`) |
| `deploy/Dockerfile` | `tesseract-ocr`, `tesseract-ocr-rus`, `tesseract-ocr-eng`, `libgl1`, `libglib2.0-0` |

## Частые ловушки

- **MAX attachment type для image — `image`** (`photo` — алиас, принимается
  defensively). `filename` в MAX не задокументирован: берём
  `filename`/`name`/`title`, иначе `None` — валидация расширения тогда
  откладывается до воркера.
- **XLS осознанно не поддерживается** ([ADR-0019](../adr/0019-document-parsing.md)):
  webhook его примет, воркер вернёт «XLS не поддерживается, пришлите файл в
  формате XLSX» (`MSG_XLS_UNSUPPORTED`), задача не создаётся.
- **PDF-скан**: `pypdf` вернёт пустой текст → `FallbackDocumentProvider` →
  `PdfOcrProvider` → vision; если vision недоступен → `DocumentUnavailable`
  → `MSG_RETRY`.
- **GigaChat Vision — два вызова** (vision → текст, потом `llm.extract`); не
  пытаться совместить `json_schema` с image-вызовом.
- **XLSX-лимиты 5×500×50**, `data_only=True` — читаются значения, а не
  формулы; большие файлы обрезаются с пометкой `[...truncated: ...]`.
- **Фикстуры тестов**: `ctx` должен содержать `vision_provider` и
  `document_provider`, иначе `KeyError` в `_process_voice`.
- **Идемпотентность не изменилась**: `max_message_id` UNIQUE и
  `tasks.voice_message_id` UNIQUE защищают все типы входа.
- **tesseract-ocr — системная зависимость**: в `deploy/Dockerfile` уже есть
  (`tesseract-ocr`, `tesseract-ocr-rus`, `tesseract-ocr-eng`); для локальной
  разработки нужен `apt-get install tesseract-ocr tesseract-ocr-rus`.
- **Лимит текста 4096** (`MAX_TEXT_LENGTH`): пустой/пробельный текст → `400`
  (не ignored), отсутствие текста без вложений → `200 ignored`.

## Как отладить

```bash
# тесты медиа-входа и финансов
python -m pytest -c tests/pytest.ini tests -k "vision or document or worker_media or media_and_finance" -q

# статус обработки конкретного сообщения
redis-cli get 'voice:<max_message_id>'

# таблица finance items в портале (нужен JWT)
curl http://localhost:8000/portal/tasks/items -H "Authorization: Bearer <jwt>"
```

Логи воркера: `stage=text_empty`, `stage=image_download_failed`,
`stage=vision_failed`, `stage=document_download_failed`,
`stage=document_failed`, `stage=xls_unsupported`, `stage=transcript_empty`.
Логи webhook: `stage=ignored reason=no_supported_media`,
`reason=unsupported_document`, `reason=file_too_large`, `reason=duplicate`.

## Как расширить

- **Новый тип входа (например, video)**: добавить значение `message_type` и
  ветку в `max_integration/webhook.py`, ветку в `worker.py::_process_voice`,
  провайдер (`VideoProvider` по образцу `VisionProvider`) и тесты.
- **Новый формат документа (например, PPTX)**: новый провайдер в
  `services/document.py` + ветка в `FallbackDocumentProvider` (расширение и
  mime) + расширение `SUPPORTED_DOCUMENT_EXTENSIONS` в webhook + тесты.
- **Новый финансовый подшаблон (например, «счёт-фактура»)**: отдельная
  Pydantic-модель в `services/extraction_templates.py` + запись в
  `TEMPLATES` + ветка в `services/extraction_mapping.py` + тесты.

## Связанные документы

- [ADR-0017](../adr/0017-multi-media-input.md) — мультимедийный вход
- [ADR-0018](../adr/0018-finance-extraction.md) — шаблон «финансы»
- [ADR-0019](../adr/0019-document-parsing.md) — парсинг документов
- [ADR-0016](../adr/0016-extraction-templates.md) — шаблоны извлечения
- [ADR-0006](../adr/0006-stt-provider-abstraction.md) — `STTProvider` (аналог)
- [how-extraction-templates-work.md](how-extraction-templates-work.md) — шаблоны извлечения
- [../api/webhooks.md](../api/webhooks.md) — приём text/image/document
- [../api/tasks.md](../api/tasks.md) — `extracted_data` для `finance`
- [../glossary.md](../glossary.md) — термины
