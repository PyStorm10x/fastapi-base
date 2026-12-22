# Глоссарий

Термины, которые встречаются в коде и документации проекта.
Каждое определение — 1–3 предложения; где есть подробное объяснение,
стоит ссылка на ADR или guide.

## Архитектура и HTTP

| Термин | Определение |
|---|---|
| **FastAPI** | Python-фреймворк для HTTP API и WebSocket на ASGI. В проекте — ядро приложения: `main.py` создаёт `FastAPI(title="Голос → задача", lifespan=lifespan)` и подключает роутеры. См. [ADR-0001](adr/0001-fastapi-as-core.md). |
| **lifespan** | Асинхронный контекстный менеджер FastAPI, выполняющийся при старте и остановке приложения. В `main.py:34` в нём создаются ARQ-пул, `httpx.AsyncClient`, Redis и задача `subscriber_loop`. |
| **Depends** | Механизм внедрения зависимостей FastAPI: функция-зависимость (например, `get_current_user`, `get_async_session`) вызывается перед обработчиком. В тестах подменяется через `dependency_overrides`. |
| **dependency override** | Подмена зависимости в тестах через `app.dependency_overrides` — так тесты подменяют сессию БД, `MaxClient` и ARQ-пул, не ходя в реальные сервисы. См. [development/testing.md](development/testing.md). |
| **Pydantic v2** | Библиотека валидации и сериализации данных. В проекте — схемы запросов/ответов (`*_app/schemas.py`) с `ConfigDict(from_attributes=True)` и `model_dump()`. См. [ADR-0001](adr/0001-fastapi-as-core.md). |
| **SQLAlchemy 2.0 async** | ORM и SQL-тулкит в асинхронном режиме. В проекте — модели с `Mapped`/`mapped_column`, движок в `database.py`, сессии через `async_sessionmaker`. См. [ADR-0002](adr/0002-sqlalchemy-2-async.md). |
| **asyncpg** | Асинхронный драйвер PostgreSQL, используемый в DSN `postgresql+asyncpg://...`. См. [ADR-0010](adr/0010-postgresql-vs-sqlite.md). |
| **Alembic** | Инструмент миграций SQLAlchemy. В проекте миграции лежат в `migrations/versions/`, а `entrypoint.sh` выполняет `alembic upgrade head` при старте контейнера. См. [ADR-0002](adr/0002-sqlalchemy-2-async.md). |

## Безопасность

| Термин | Определение |
|---|---|
| **JWT** | JSON Web Token — подписанный токен с payload `{"sub": "<user_id>", "exp": ...}`. Выпускается в `auth.py::create_access_token` (HS256, секрет `JWT_SECRET`). См. [api/auth.md](api/auth.md). |
| **Bearer-токен** | Способ передать JWT в заголовке `Authorization: Bearer <token>`. В коде проверяется через `OAuth2PasswordBearer(tokenUrl="/auth/login")` в `users_app/dependencies.py`. |
| **Fernet** | Симметричное аутентифицированное шифрование из `cryptography`. В проекте шифрует `bot_token` и `webhook_secret` перед сохранением в `max_bots` (`services/crypto.py`). См. [ADR-0007](adr/0007-fernet-encryption.md). |
| **HMAC** | Код аутентификации сообщения на основе хэша. В webhook секрет сравнивается через `hmac.compare_digest` — это защищает от атак по времени. См. [guides/how-max-bot-works.md](guides/how-max-bot-works.md). |
| **Webhook** | HTTP-запрос от внешнего сервиса на наш сервер при событии. MAX отправляет webhook на `POST /webhooks/max` (общий бот) или `POST /webhooks/max/{user_id}` (свой бот) при новом сообщении/команде. См. [api/webhooks.md](api/webhooks.md), [guides/how-max-bot-works.md](guides/how-max-bot-works.md). |
| **Ссылка-вход (portal link)** | JWT с `purpose="portal_link"` и `sub=user_id`, который бот присылает кнопкой «Открыть портал». Не принимается как Bearer для API; обменивается на `access_token` через `POST /auth/portal-link` (страница `/portal/enter`). TTL — `PORTAL_LINK_EXPIRE_MINUTES`. См. [api/auth.md](api/auth.md). |
| **max_user_id** | Идентификатор пользователя MAX (`sender.user_id` / `callback.user.user_id`). Хранится в `users.max_user_id` (UNIQUE): один MAX-пользователь = один аккаунт портала в режиме общего бота. См. [guides/how-max-bot-works.md](guides/how-max-bot-works.md). |
| **X-Max-Bot-Api-Secret** | HTTP-заголовок, в котором MAX передаёт `webhook_secret` бота. Проверяется в `max_integration/webhook.py::verify_max_secret`. |

## Очередь и события

| Термин | Определение |
|---|---|
| **ARQ** | Асинхронная очередь задач на Redis. В проекте — `worker.py::WorkerSettings` и функция `process_voice`. См. [ADR-0003](adr/0003-arq-vs-celery.md), [guides/how-arq-works.md](guides/how-arq-works.md). |
| **Worker** | Процесс, который забирает задачи из очереди ARQ и выполняет их. Запускается командой `arq worker.WorkerSettings`; в `deploy/docker-compose.yml` — сервис `arq-worker`. |
| **Redis Pub/Sub** | Механизм «опубликовал — все подписчики получили» без хранения истории. Воркер публикует события в канал `ws:events`, а FastAPI читает их через `subscriber_loop`. См. [ADR-0004](adr/0004-redis-single-instance.md), [guides/how-websocket-works.md](guides/how-websocket-works.md). |
| **WebSocket** | Двустороннее постоянное соединение поверх HTTP. Портал подключается к `/ws/tasks?token=<jwt>` и получает события `task_created`, `task_updated`. См. [api/websocket.md](api/websocket.md). |
| **ConnectionManager** | Класс в `tasks_app/websocket.py` с `dict[int, set[WebSocket]]`: хранит сокеты по `user_id` и рассылает им события через `publish_local`. См. [guides/how-websocket-works.md](guides/how-websocket-works.md). |

## Надёжность

| Термин | Определение |
|---|---|
| **Идемпотентность** | Свойство операции: повторный вызов не меняет результат. В проекте — три уровня: `voice_messages.max_message_id` UNIQUE, `tasks.voice_message_id` UNIQUE и Redis-статус `voice:{mid}`. См. [ADR-0008](adr/0008-idempotency-voice-message-id.md), [guides/how-idempotency-works.md](guides/how-idempotency-works.md). |
| **Retry и backoff** | Повтор операции при временной ошибке с паузой, растущей экспоненциально. В `services/retry.py::retry_async` — до 3 попыток с задержкой `2**attempt` секунд; повторяются только ошибки, признанные `is_retryable`. См. [guides/how-arq-works.md](guides/how-arq-works.md). |
| **max_message_id** | Идентификатор сообщения в MAX (`message.body.mid`). Хранится в `voice_messages` с ограничением UNIQUE — дубликат webhook не создаёт вторую запись. |
| **voice_message_id** | Внешний ключ задачи (`tasks.voice_message_id`) на запись `voice_messages` с ограничением UNIQUE — дубликат обработки не создаёт вторую задачу. |
| **Мультитенантность** | Изоляция данных разных пользователей в одном приложении. В проекте: общий MAX-бот (`users.max_user_id` UNIQUE) или свой бот у пользователя (`max_bots.user_id` UNIQUE); все запросы фильтруются по `user_id` из JWT. См. [ADR-0005](adr/0005-multitenancy-one-bot-per-user.md), [guides/how-multitenancy-works.md](guides/how-multitenancy-works.md). |
| **Физическое удаление** | `DELETE /tasks/{id}` удаляет задачу из БД без архива и публикует WS-событие `task_deleted` (`{"id": ...}`). `TaskStatus.cancelled` остаётся в enum только для старых записей. См. [ADR-0015](adr/0015-soft-delete-tasks.md). |
| **«Дать пинка» (`/stimul`)** | Художественный разбор задач и финансов от дворецкого: LLM (`LLMClient.generate`, temperature 0.95) + fallback `build_stimul_text`; 1–3 абзаца. `services/motivation.py` (`collect_user_stats`, `generate_stimul`), эндпоинт `GET /tasks/stimul`, команда `/stimul` и callback `stimul` в боте, кнопка в портале. |
| **«Дать совет» (`/advice`)** | Разбор планов и финансов от личного коуча-тренера: LLM (`LLMClient.generate`, temperature 0.7) + fallback `build_advice_text`; эндпоинт `GET /tasks/advice`, команда `/advice` и callback `advice` в боте, кнопка рядом с «Дать пинка» в портале. |
| **display_name** | Имя пользователя из профиля MAX (`first_name` + `last_name`), хранится в `users.display_name`, отдаётся в `UserRead`; портал показывает его вместо ID. |

## Интеграции

| Термин | Определение |
|---|---|
| **STT** | Speech-to-Text — распознавание речи. В проекте абстрагировано интерфейсом `STTProvider` в `services/stt.py`. См. [ADR-0006](adr/0006-stt-provider-abstraction.md), [guides/how-stt-works.md](guides/how-stt-works.md). |
| **STTProvider** | Абстрактный базовый класс с методом `transcribe(file_bytes, mime)`. Конкретные реализации: `StubProvider`, `GigaAMProvider`, `SaluteSpeechProvider`, `FallbackProvider`. |
| **FallbackProvider** | Провайдер-обёртка: пробует primary, при любой ошибке — secondary; если упали оба, выбрасывает `STTUnavailable`. |
| **STTUnavailable** | Исключение «все STT-провайдеры недоступны». Оно не считается retryable — все варианты уже испробованы, повторять бессмысленно. |
| **GigaAM** | Провайдер STT, обращающийся к HTTP-эндпоинту `/transcribe` (по умолчанию `http://localhost:8001`, переменная `GIGAAM_URL`). |
| **SaluteSpeech** | Внешний STT API от Сбера (`smartspeech.sber.ru`). Требует `SALUTE_API_KEY`; из-за изменения условий продажи используется в fallback-цепочке. |
| **LLM** | Large Language Model — языковая модель, извлекающая структуру задачи из текста. В проекте абстрагировано интерфейсом `LLMClient` (`services/llm.py`). См. [guides/how-gigachat-works.md](guides/how-gigachat-works.md). |
| **GigaChat** | LLM от Сбера. `GigaChatClient` получает OAuth-токен и вызывает `chat/completions`; в тестах заменяется `StubLLMClient`. |
| **JSON-schema response_format** | Параметр запроса к GigaChat `response_format={"type": "json_schema", ...}`, заставляющий модель вернуть JSON по заданной схеме. Плюс `temperature=0` для стабильности. См. [ADR-0014](adr/0014-gigachat-json-schema.md). |
| **MaxClient** | HTTP-клиент MAX Bot API (`max_integration/client.py`): `get_me`, `set_webhook`, `delete_webhook`, `send_message`, `get_file`. В тестах подменяется `FakeMaxClient`. |
| **Jinja2 и портал на ванильном JS** | Jinja2 рендерит HTML-каркасы портала (`templates/`), а `static/js/portal.js` и `static/css/app.css` реализуют вкладки, дизайн-систему и работу с REST/WebSocket без сборки и CDN. См. [ADR-0011](adr/0011-jinja2-htmx-no-spa.md). |
| **Канбан-доска** | Вкладка портала «Канбан» — отдельный от задач инструмент: 4 фиксированные колонки (`backlog`, `in_progress`, `review`, `done`) с пользовательскими названиями (`users.kanban_columns`) и карточки `kanban_cards`. API `/kanban*`, WS-событие `kanban_updated`. См. [api/kanban.md](api/kanban.md). |
| **KanbanCard** | Модель `kanban_app/models.py`: карточка доски (`id`, `user_id`, `title`, `description`, `column`, `position`, `created_at`, `updated_at`), не связана с `Task`. |
| **Traefik и acme.json** | Traefik — существующий reverse-proxy на сервере, получающий TLS-сертификаты Let's Encrypt; наш `api` подключается к его сети `web` и размечен метками в `deploy/docker-compose.yml`. Сертификаты хранятся в файле `acme.json`, которому на Linux нужны права `600`. См. [operations/deployment.md](operations/deployment.md). |

## Шаблоны извлечения (extraction templates)

| Термин | Определение |
|---|---|
| **extraction_template** | Поле `users.extraction_template` (`String(64)`, `default='task_finance'`) — выбранный пользователем шаблон извлечения. Меняется через `GET/PUT /settings/template`; скрытые `task`/`finance` не доступны. См. [ADR-0016](adr/0016-extraction-templates.md). |
| **template_type** | Поле `tasks.template_type` (`String(64)`, `default='task_finance'`) — имя шаблона, по которому извлечена задача (`task_finance`, `crm_activity`, `field_report`, `shift_handover`; у старых задач — `task`, `finance`). |
| **extracted_data** | Поле `tasks.extracted_data` (`JSON`, nullable) — полный payload от LLM (`model_dump(mode="json")`); для сообщений заполняется для всех шаблонов; для `task_finance` содержит поля задачи и `items`. |
| **ExtractionTemplate** | Frozen dataclass в `services/extraction_templates.py`: `name`, `title_ru`, `model_class` и свойство `json_schema` (`model_class.model_json_schema()`). |
| **CrmActivityExtraction** | Pydantic-модель CRM-активности: `company_name`, `contact_person`, `next_action`, `next_action_date`, `deal_value`, `sentiment`, `raw_notes`. |
| **FieldReportExtraction** | Pydantic-модель полевого отчёта: `report_type`, `expenses`, `incidents`, `raw_notes`. |
| **ShiftHandoverExtraction** | Pydantic-модель передачи смены: `shift_status`, `equipment_issues`, `inventory_notes`, `safety_incidents`, `next_shift_recommendations`. |
| **ExpenseItem / IncidentItem** | Вложенные Pydantic-модели для `FieldReportExtraction`: строка расхода (`amount`, `currency`, `category`, `vendor`, `payment_method`, `object`) и инцидент (`description`, `priority`, `assignee`). |
| **TaskFinanceExtraction** | Pydantic-модель объединённого шаблона `task_finance` («Задачи и финансы»): `title`, `description`, `due_at`, `assignee` (обязательные, nullable), `items: list[FinanceItem]`, `raw_notes`; одинаковые операции дедуплицируются. |
| **FinanceExtraction** | Pydantic-модель старого шаблона `finance`: `items: list[FinanceItem]` и `raw_notes` (`extra="forbid"`); скрыта из настроек. См. [ADR-0018](adr/0018-finance-extraction.md). |
| **FinanceItem** | Элемент списка операций в `TaskFinanceExtraction`/`FinanceExtraction`: `entry_type`, `amount`, `currency` (`"RUB"`), `category`, `description`, `occurred_at`, `vendor`, `payment_method`. |
| **entry_type** | Поле `FinanceItem` — тип финансовой операции: `income` (доход) или `expense` (расход). В портале отображается как «Доход»/«Расход». |
| **map_to_task_fields** | Функция в `services/extraction_mapping.py`: маппит payload шаблона в базовые поля `Task` (`title`, `description`, `due_at`, `assignee`). Для `task_finance` — `_map_task_finance`, для `finance` — `_map_finance`. |
| **stimul_prompt / advice_prompt** | Поля `users` (Text, nullable) — пользовательские промпты для «Дать пинка» и «Дать совет»; `stimul_max_chars`/`advice_max_chars` — лимиты длины ответа. API: `GET/PUT /settings/prompts`. |

## Мультимедиа и документы

| Термин | Определение |
|---|---|
| **message_type** | Поле `voice_messages.message_type` (`String(16)`, `default='voice'`) — тип входа: `voice`, `text`, `image`, `document`. Воркер ветвится по нему в `_process_voice`. См. [ADR-0017](adr/0017-multi-media-input.md). |
| **text_content** | Поле `voice_messages.text_content` (`Text`, nullable) — текст сообщения для `message_type='text'`; воркер использует его как `transcript`. |
| **original_filename** | Поле `voice_messages.original_filename` (`String(255)`, nullable) — имя файла документа из MAX (`attachment.filename`, fallback `payload.filename`/`name`/`title`), используется для маршрутизации по расширению и проверки `.xls`. |
| **file_url** | Поле `voice_messages.file_url` (`Text`, nullable) — подписанная ссылка на медиа из `payload.url`; по ней воркер скачивает файл (fallback — `file_id`). |
| **VisionProvider** | Абстрактный базовый класс OCR-провайдера в `services/vision.py`: `async def extract_text(image_bytes, mime) -> str`. См. [ADR-0017](adr/0017-multi-media-input.md). |
| **GigaChatVisionProvider** | Multimodal-провайдер GigaChat: отправляет изображение как `image_url` с data-URL и возвращает свободный текст (OCR); структуру далее извлекает `llm.extract`. |
| **TesseractProvider** | Локальный OCR-провайдер через `pytesseract` (`lang="rus+eng"`, fallback `eng`); системная зависимость `tesseract-ocr` установлена в `deploy/Dockerfile`. |
| **StubVisionProvider** | Детерминированный vision-провайдер для тестов (`services.vision.StubProvider`, возвращает `STUB_IMAGE_TEXT`). |
| **FallbackVisionProvider** | Провайдер-обёртка `services.vision.FallbackProvider`: пробует primary, при ошибке — secondary; если упали оба — `VisionUnavailable`. |
| **VisionUnavailable** | Исключение «все vision-провайдеры недоступны»; не retryable. В воркере → статус `failed` + `MSG_RETRY`. |
| **DocumentProvider** | Абстрактный базовый класс парсера документов в `services/document.py`: `async def extract_text(file_bytes, filename, mime) -> str`. См. [ADR-0019](adr/0019-document-parsing.md). |
| **PdfTextProvider** | `DocumentProvider` для текстового слоя PDF через `pypdf`; короткий текст не считает ошибкой (решает `FallbackDocumentProvider`). |
| **PdfOcrProvider** | `DocumentProvider` для сканов PDF: `PyMuPDF` (`fitz`) рендерит до 10 страниц в PNG (`dpi=150`), текст извлекает `VisionProvider` (DI через конструктор). |
| **DocxProvider** | `DocumentProvider` для DOCX через `python-docx`: `paragraphs` + таблицы (строки через `" | "`). |
| **TxtProvider** | `DocumentProvider` для TXT и CSV: декодирование `utf-8` с `errors="replace"`; пустой файл → `DocumentUnavailable`. |
| **XlsxProvider** | `DocumentProvider` для XLSX через `openpyxl` (`data_only=True`, `read_only=True`); лимиты 5 листов × 500 строк × 50 колонок; формат `### Sheet: <name>` + `col | col`. |
| **StubDocumentProvider** | Детерминированный document-провайдер для тестов (`STUB_DOCUMENT_TEXT`). |
| **FallbackDocumentProvider** | `DocumentProvider` с маршрутизацией по расширению/`mime`: PDF → текст, при `< 50` символов → OCR; `xls` → `DocumentUnavailable`; неизвестный формат → `DocumentUnavailable`. |
| **DocumentUnavailable** | Исключение «документ не распознан / формат не поддерживается»; не retryable. В воркере → статус `failed` + `MSG_RETRY`. |
| **MAX_DOCUMENT_SIZE_BYTES** | Лимит размера документа — 20 MB (в webhook и воркере); для voice/image действует `MAX_FILE_SIZE_BYTES` = 10 MB. |
| **MSG_XLS_UNSUPPORTED** | Ответ пользователю в MAX для `.xls`: «XLS не поддерживается, пришлите файл в формате XLSX». Webhook `.xls` принимает, воркер отклоняет без создания задачи. |
| **openpyxl** | Библиотека чтения/записи XLSX. В проекте — только чтение (`XlsxProvider`), `pandas` для Excel не используется. |
| **pypdf** | Библиотека чтения PDF; используется в `PdfTextProvider` для извлечения текстового слоя. |
| **python-docx** | Библиотека чтения DOCX; используется в `DocxProvider` (`paragraphs` + `tables`). |
| **PyMuPDF** | Библиотека рендера PDF (импортируется как `fitz`); используется в `PdfOcrProvider` для растрирования страниц под OCR. |

## Наблюдаемость

| Термин | Определение |
|---|---|
| **ContextVar** | Контекстная переменная Python (`contextvars.ContextVar`) — значение, доступное в текущей задаче/контексте. `request_id_var` в `services/logging.py` хранит `request_id` запроса, чтобы форматтер логов мог его добавить. См. [guides/how-request-id-works.md](guides/how-request-id-works.md). |
| **request_id** | UUID, генерируемый middleware в `main.py` на каждый HTTP-запрос. Передаётся в ARQ-джоб `process_voice(..., request_id)` и попадает в JSON-логи. См. [guides/how-request-id-works.md](guides/how-request-id-works.md). |
| **Structured logging** | Логи в виде JSON-объектов с фиксированными полями (`timestamp`, `level`, `event`, `request_id`, `stage`, ...). Реализовано `JsonFormatter` в `services/logging.py`. См. [ADR-0012](adr/0012-structured-json-logging.md). |

## Связанные документы

- [index.md](index.md) — навигация по документации
- [architecture.md](architecture.md) — общая картина
- [adr/README.md](adr/README.md) — индекс архитектурных решений
