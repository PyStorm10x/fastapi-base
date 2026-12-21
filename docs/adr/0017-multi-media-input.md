# ADR-0017: Мультимедийный вход — voice, text, image, document

- **Статус:** Accepted
- **Дата:** 2026-12-19
- **Связанные:** [ADR-0016](0016-extraction-templates.md), [ADR-0019](0019-document-parsing.md), [ADR-0008](0008-idempotency-voice-message-id.md), [../guides/how-media-and-finance-work.md](../guides/how-media-and-finance-work.md)

## Контекст

Изначально webhook MAX обрабатывал только сообщения с аудио-вложением
(`audio` или `voice`). Текстовые сообщения игнорировались
(`stage=ignored reason=no_voice`), изображения и документы — тоже: для них не
было ни колонок в БД, ни провайдеров, ни веток в воркере.

B2B-клиенты хотят разные сценарии на одном и том же движке:

- «фото чека → расход» (изображение);
- «PDF-счёт / отчёт XLSX → операция» (документ);
- «набрал текстом → задача» (проще и быстрее голоса).

При этом таблицу `voice_messages` переименовывать не хотелось: это миграция
всех FK, индексов и запросов, ломающая историю и существующие данные.

## Решение

### Модель данных

В таблицу `voice_messages` добавлены поля (миграция
`migrations/versions/b8d4c6e2a1f3_add_message_type_and_document_fields.py`,
`batch_alter_table`):

- `message_type: String(16)`, NOT NULL, `default='voice'`,
  `server_default='voice'` — `voice` | `text` | `image` | `document`;
- `text_content: Text`, nullable — текст сообщения для `message_type='text'`;
- `original_filename: String(255)`, nullable — имя файла документа;
- `file_id` стал nullable — у текстовых сообщений файла нет.

Таблица по-прежнему называется `voice_messages` (см. «Последствия»).

### Webhook (`max_integration/webhook.py`)

- Приоритет вложений при нескольких: `audio`/`voice` > `image`/`photo` >
  `document`/`file` (`_extract_media`).
- Текст (`message.body.text`) обрабатывается только если вложений нет —
  текст уступает вложению. Отсутствие текста → `200 ignored`
  (`reason=no_supported_media`); пустая/пробельная строка или длина
  `> 4096` (`MAX_TEXT_LENGTH`) → `400`, чтобы MAX не ретраил.
- Изображения: `attachment.type == "image"` (принимается алиас `"photo"`),
  `file_id = payload.token or payload.url`, `file_url = payload.url`, лимит
  10 MB (`MAX_FILE_SIZE_BYTES`).
- Документы: `attachment.type in ("document", "file")`, имя файла берётся
  из `attachment.filename` (актуальный MAX `FileAttachment`), затем
  defensively из `payload.filename` / `name` / `title`, иначе `None`; лимит
  20 MB (`MAX_DOCUMENT_SIZE_BYTES`); расширения
  `pdf, docx, txt, csv, xlsx, xls` (`SUPPORTED_DOCUMENT_EXTENSIONS`).
  Неизвестное расширение (`.exe`, `.zip`) → `200 ignored`
  (`reason=unsupported_document`). `.xls` webhook принимает, воркер
  отклоняет с `MSG_XLS_UNSUPPORTED` (см. [ADR-0019](0019-document-parsing.md)).
- Если `attachment.size` (или fallback `payload.size`) передан и превышает
  лимит → `200 ignored` (`reason=file_too_large`); иначе лимит проверяет
  воркер при скачивании.
- Медиа скачивается воркером по `file_url` (`payload.url`, подписанная ссылка
  MAX) без `Authorization`; fallback — старый путь `/files/{file_id}`.

### Воркер (`worker.py::_process_voice`)

Ветвление по `message_type` после проверки идемпотентности и получения
`bot_token`:

- `text` → `transcript = voice.text_content` (пустой → `stage=text_empty`,
  статус `failed`, `MSG_RETRY`);
- `image` → `get_file` → лимит 10 MB → `vision_provider.extract_text(bytes,
  "image/jpeg")` → `transcript`;
- `document` → если `original_filename` оканчивается на `.xls` →
  `MSG_XLS_UNSUPPORTED` без скачивания; иначе `get_file` → лимит 20 MB →
  `document_provider.extract_text(bytes, filename, "application/octet-stream")`
  → `transcript`;
- `voice` (по умолчанию) → существующий flow: `get_file` → `STTProvider` →
  `transcript` (не менялся).

Дальше всё общее: `voice.transcript = transcript` (для всех типов — аудит),
защита от пустого `transcript` (`stage=transcript_empty` → `failed` +
`MSG_RETRY`), выбор шаблона, `llm.extract`, `map_to_task_fields`, `Task`,
ответ в MAX, статус в Redis, `PUBLISH ws:events`.

В `startup` в `ctx` добавлены `vision_provider = get_vision_provider(...)` и
`document_provider = get_document_provider(vision_provider=...)`.

### VisionProvider (`services/vision.py`)

Абстракция по образцу `STTProvider` ([ADR-0006](0006-stt-provider-abstraction.md)):

- `VisionProvider.extract_text(image_bytes, mime) -> str`;
- `GigaChatVisionProvider` — multimodal-запрос к GigaChat (image content part:
  `{"type": "image_url", "image_url": {"url": "data:<mime>;base64,..."}}`);
  возвращает **свободный текст** (OCR), извлечение структуры делает
  следующий вызов `llm.extract` — **два вызова**, без
  `extract_with_image` и без `response_format=json_schema` на image-вызове;
- `TesseractProvider` — локальный OCR (`pytesseract`, `lang="rus+eng"`,
  fallback на `eng`); системная зависимость `tesseract-ocr` добавлена в
  `deploy/Dockerfile` (`tesseract-ocr`, `tesseract-ocr-rus`,
  `tesseract-ocr-eng`);
- `StubProvider` — детерминированный `STUB_IMAGE_TEXT`;
- `FallbackProvider` — primary → secondary (`auto` = GigaChat Vision →
  Tesseract);
- `VisionUnavailable` — не retryable (все провайдеры уже попробованы);
- `get_vision_provider(http_client)` по `settings.vision_provider`
  (`stub` | `tesseract` | `gigachat` | `auto`; неизвестное → warning + stub).

### DocumentProvider (`services/document.py`)

Отдельная абстракция для документов — подробно в
[ADR-0019](0019-document-parsing.md).

## Последствия

### Положительные

- Три-четыре типа входа (голос, текст, изображение, документ) работают на
  одном движке: LLM получает `transcript` и не знает, откуда он взялся
  (transcript-agnostic).
- Обратная совместимость: голосовой flow не изменился, миграция только
  добавляет nullable-колонки и `server_default='voice'`.
- Документы (PDF, DOCX, TXT, CSV, XLSX) вынесены в отдельную абстракцию
  `DocumentProvider` с fallback-маршрутизацией по расширению/mime.
- Идемпотентность не изменилась: `max_message_id` UNIQUE и
  `tasks.voice_message_id` UNIQUE защищают все типы входа.

### Отрицательные

- Таблица `voice_messages` называется `voice_*`, но хранит и `text`, и
  `image`, и `document` — осознанный компромисс: миграционный ад
  переименования перевешивает косметику.
- Vision/OCR — дополнительная зависимость (GigaChat Vision или tesseract);
  в `deploy/Dockerfile` добавлен `tesseract-ocr` с языковыми пакетами, образ
  вырос до ~1.3 GB.
- GigaChat Vision — два вызова (лишний токен и задержка), зато проще
  абстракция и не нужно полагаться на `json_schema` для multimodal.
- Имя файла документа из MAX ненадёжно: поле `filename` не задокументировано,
  поэтому валидация расширения откладывается до воркера, если имя `None`.

### Нейтральные

- `message_type` — строка, а не Enum: простота и совместимость с SQLite/
  PostgreSQL, но нет валидации значения на уровне БД.
- Текстовые сообщения используют тот же `voice_messages` и тот же джоб
  `process_voice` — отдельных очередей не появилось.

## Рассмотренные альтернативы

### Альтернатива A: переименовать `voice_messages` → `messages`
- Плюсы: честная семантика.
- Минусы: миграция всех FK/индексов/запросов, ломает историю и внешние
  ссылки на таблицу.
- Почему отклонена: риск и объём миграции не оправданы.

### Альтернатива B: отдельные таблицы `image_messages`, `document_messages`
- Плюсы: чистая семантика, поля не размываются.
- Минусы: N+1 в воркере, дублирование полей (`user_id`, `max_message_id`
  UNIQUE, `transcript`, `chat_id`), три независимые идемпотентности.
- Почему отклонена: дублирование и разветвление кода.

### Альтернатива C: одна общая таблица `messages` с полиморфизмом (`type` + `payload` JSON)
- Плюсы: гибко, легко добавить новые типы.
- Минусы: теряется типизация полей, `transcript` и `file_id` размываются,
  ломает существующие запросы к `voice_messages`.
- Почему отклонена: для MVP избыточно.

### Альтернатива D: GigaChat Vision сразу с `response_format=json_schema`
- Плюсы: один вызов вместо двух.
- Минусы: документация не гарантирует совместимость multimodal и
  `json_schema`, риск тихой поломки при обновлении модели.
- Почему отклонена: в пользу двух вызовов (vision → текст → LLM extract).

## Ссылки и связанные документы

- Код: [`max_integration/webhook.py`](../../max_integration/webhook.py),
  [`max_integration/models.py`](../../max_integration/models.py),
  [`services/vision.py`](../../services/vision.py),
  [`services/document.py`](../../services/document.py),
  [`worker.py`](../../worker.py),
  [`migrations/versions/b8d4c6e2a1f3_add_message_type_and_document_fields.py`](../../migrations/versions/b8d4c6e2a1f3_add_message_type_and_document_fields.py)
- Guide: [../guides/how-media-and-finance-work.md](../guides/how-media-and-finance-work.md)
- API: [../api/webhooks.md](../api/webhooks.md)
- Связанные ADR: [ADR-0016](0016-extraction-templates.md),
  [ADR-0019](0019-document-parsing.md),
  [ADR-0008](0008-idempotency-voice-message-id.md),
  [ADR-0006](0006-stt-provider-abstraction.md)
