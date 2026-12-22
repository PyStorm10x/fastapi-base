<h1 align="center">Слово в дело</h1>

<p align="center">
  Голос, текст, фото и документы в MAX → структурированные задачи и финансы
  в веб-портале. FastAPI + GigaChat + ARQ.
</p>

<p align="center">
  <img src="https://github.com/PyStorm10x/fastapi-base/actions/workflows/ci.yml/badge.svg" alt="CI">
  <img src="https://img.shields.io/badge/python-3.12-blue" alt="Python 3.12">
  <img src="https://img.shields.io/badge/FastAPI-powered-brightgreen" alt="FastAPI">
  <img src="https://img.shields.io/badge/PostgreSQL-16-blue" alt="PostgreSQL 16">
  <img src="https://img.shields.io/badge/tests-289%20passed%20%7C%201%20skipped-brightgreen" alt="Tests">
  <img src="https://img.shields.io/badge/license-MIT-blue" alt="License MIT">
</p>

## Демо

Голосовое в MAX → задача в портале за ≤30 секунд.

## Что это

Менеджеры, мастера, ИП теряют задачи, договорённости и расходы в переписках.
Этот сервис принимает голос, текст, фото и документы в MAX, извлекает из них
структуру через GigaChat и показывает в веб-портале. Каждый пользователь — свой
независимый бот.

4 пользовательских шаблона извлечения: «Задачи и финансы» (бот сам понимает,
задача это, чек или и то и другое), CRM-активность, полевой отчёт и передача
смены — выбор в настройках (`GET/PUT /settings/template`). Один движок под
разные сегменты: отдел продаж, стройка/клининг, производство, ИП с финансовым
учётом.

FastAPI + SQLAlchemy 2.0 async + Alembic + ARQ + Redis + PostgreSQL, 289 тестов
(SQLite + PostgreSQL), CI на двух диалектах, деплой в Docker Compose за
существующим Traefik (TLS).

## Возможности

- 🎙 **Голос** → задача через STT (GigaAM / SaluteSpeech / stub) + GigaChat.
- 💬 **Текст** → задача напрямую, без STT.
- 🖼 **Изображения** (чеки) → GigaChat Vision или Tesseract → транскрипт → LLM.
- 📄 **Документы** (PDF, DOCX, TXT, CSV, XLSX) → pypdf / python-docx / openpyxl;
  сканы PDF — через OCR (vision).
- 🧩 **4 шаблона извлечения**: «Задачи и финансы» (задача, чек или всё
  сразу), CRM-активность, полевой отчёт, передача смены.
- 📋 **Канбан-доска**: отдельный от задач инструмент планирования — 4 колонки
  с настраиваемыми названиями, карточки с drag-and-drop (`/kanban`).
- 🏢 **Мультитенантность**: свой MAX-бот у каждого пользователя
  (`UNIQUE(user_id)`), фильтрация всех запросов по JWT.
- 🔁 **Идемпотентность**: дубликат webhook не создаёт дубль задачи
  (`max_message_id` UNIQUE, `tasks.voice_message_id` UNIQUE).
- ⚡ **WebSocket**: live-обновление списка задач (Redis Pub/Sub).
- 🔐 **Безопасность**: `bot_token` и `webhook_secret` шифруются Fernet;
  секреты не в логах и не в API-ответах.
- 🔁 **Retry с классификацией**: транзиентные (5xx/429/сеть) — 3 попытки
  с backoff; постоянные — сразу failed + `MSG_RETRY`.
- 🧪 **289 тестов**, CI: `test-sqlite` (ruff + pytest) и `test-postgres`
  (PostgreSQL 16 + `TEST_DB_URL`).
- 🐳 **Docker Compose** (`deploy/`: postgres, redis, api, arq-worker) за
  существующим Traefik с TLS от Let's Encrypt; CI публикует образ в Docker Hub
  и деплоит по SSH.

**Почему STT за абстракцией.** SaluteSpeech — внешний API с меняющимися
условиями (продажа пакетов физлицам прекращена), а GigaAM можно развернуть
локально. Поэтому STT вынесен за интерфейс `STTProvider` с fallback-цепочкой
primary → secondary (`GigaAM` / `SaluteSpeech`) и `STTUnavailable`: замена или
отключение провайдера не затрагивает воркер и бизнес-логику. Подробнее —
[docs/guides/how-stt-works.md](docs/guides/how-stt-works.md).

## Для кого

| Сегмент | Шаблон | Что даёт |
|---|---|---|
| Отдел продаж B2B | `crm_activity` | Из голосового — компания, контакт, next_action, deal_value, sentiment |
| Стройка / клининг | `field_report` | Расходы + инциденты из одного сообщения |
| Производство / ритейл / охрана | `shift_handover` | Статус смены, проблемы оборудования, склад, безопасность |
| ИП / мастер / небольшой бизнес | `task_finance` | Задачи и финансы из голоса, текста, фото чека, PDF/XLSX: приход, расход, перевод |
| Все | `task_finance` | Классическая задача (title, description, due_at, assignee) — бот определяет сам |

## Как это работает

```mermaid
flowchart LR
    MAX["MAX Messenger"] -->|"webhook POST /webhooks/max/{user_id}"| API["FastAPI<br/>main.py"]
    API -->|"INSERT voice_messages"| DB[("PostgreSQL")]
    API -->|"enqueue process_voice"| R["Redis"]
    R -->|"очередь ARQ"| W["ARQ worker<br/>worker.py"]
    W -->|"voice / text / image / document"| P{"message_type"}
    P -->|"voice"| STT["STTProvider<br/>GigaAM / SaluteSpeech / Stub"]
    P -->|"text"| TXT["text_content"]
    P -->|"image"| VIS["VisionProvider<br/>GigaChat Vision / Tesseract / Stub"]
    P -->|"document"| DOC["DocumentProvider<br/>PDF / DOCX / TXT / XLSX"]
    STT --> LLM["LLMClient<br/>GigaChat / Stub"]
    TXT --> LLM
    VIS --> LLM
    DOC --> LLM
    LLM -->|"Task (template_type)"| W
    W -->|"get_file / send_message"| MAXAPI["MAX Bot API"]
    W -->|"INSERT tasks"| DB
    W -->|"SET voice:{mid} / PUBLISH ws:events"| R
    R -->|"subscriber_loop"| API
    API -->|"WebSocket /ws/tasks"| PORTAL["Портал<br/>Jinja2 + JS"]
    PORTAL -->|"REST /tasks, /settings"| API
```

Webhook принимает voice/text/image/document → ARQ → воркер: STT /
`text_content` / Vision / DocumentProvider → transcript → GigaChat (по шаблону
пользователя) → Task → портал (WebSocket). Подробнее —
[docs/architecture.md](docs/architecture.md).

## Быстрый старт

### Локально

```bash
cp .env.example .env
# заполнить JWT_SECRET, FERNET_KEY, GIGACHAT_CREDENTIALS
# PostgreSQL и Redis — на localhost (или укажите SQLite в DB_URL)
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
alembic upgrade head
uvicorn main:app --reload                           # в отдельном терминале: arq worker.WorkerSettings
curl http://localhost:8000/health                   # → {"status":"ok"}
```

После старта:

- **Общий MAX-бот (рекомендуется, в т.ч. для портфолио).** Укажите в `.env`
  `MAX_BOT_TOKEN` и `MAX_WEBHOOK_SECRET` (и публичный `MAX_WEBHOOK_BASE_URL`).
  При старте приложение само регистрирует webhook `POST /subscriptions` на
  `/webhooks/max` и меню команд `PATCH /me/commands`. Пользователь пишет боту
  `/start` — создаётся аккаунт портала, привязанный к его MAX `user_id`; бот
  присылает логин, пароль и кнопку «Открыть портал» (вход по ссылке
  `/portal/enter?token=...`). Имя из профиля MAX (`display_name`) показывается
  в портале вместо ID. Ссылка «Открыть портал» сразу открывает вкладку
  «Задачи». Кнопка «Задачи» присылает список актуальных задач (дата, время,
  задача и описание), «О проекте» — рассказ о возможностях, `/stimul` («Дать
  пинка») — художественный разбор задач и финансов от дворецкого (LLM +
  fallback), `/advice` («Дать совет») — разбор от коуча. Удаление — командой
  `/delete` в чате. См.
  [docs/user-guide.md](docs/user-guide.md#регистрация-и-вход-через-max-бота).
- **Свой бот у пользователя.** Регистрация на `/register` → `/login` →
  `/portal` → вкладка «Настройки» → сохранить токен и webhook-секрет MAX-бота
  (форма портала вызывает `PUT /settings/max`) → отправить боту сообщение.
  Токен берётся на
  [business.max.ru](https://business.max.ru/self) в разделе «Чат-боты» →
  «Настройки»; в этом режиме он **не задаётся** в `.env` — каждый
  пользователь хранит свой токен зашифрованным в БД.

> В dev без запущенного Redis старт приложения занимает ~10–11 секунд
> (ретраи подключения ARQ pool), после чего webhook возвращает 503, пока
> Redis не появится. В проде с Redis этого нет.

### Production-деплой

На сервере с уже работающим Traefik используется конфигурация из `deploy/`:
`deploy/docker-compose.yml` (postgres, redis, api, arq-worker во внешней сети
`web`), `deploy/Dockerfile` и `deploy/deploy.sh`. Шаблон окружения — единый
`.env.example` (на сервере `cp .env.example deploy/.env`). Push в `main`
запускает GitHub Actions: тесты → сборка и публикация образа `voice-task` в
Docker Hub → SSH-деплой → Telegram-уведомление. Подробно —
[docs/operations/deployment.md](docs/operations/deployment.md) и
[docs/VPS_CHECKLIST.md](docs/VPS_CHECKLIST.md).

Пошагово локально — [docs/development/setup.md](docs/development/setup.md).

### Переменные окружения

| Переменная | Назначение | Пример |
|---|---|---|
| `DB_URL` | DSN PostgreSQL (asyncpg) или SQLite для dev | `postgresql+asyncpg://app:app@localhost:5432/app` |
| `REDIS_URL` | Redis для ARQ и Pub/Sub | `redis://localhost:6379/0` |
| `JWT_SECRET` | Секрет подписи JWT (обязателен, ≥32 символов) | `python -c "import secrets; print(secrets.token_urlsafe(48))"` |
| `FERNET_KEY` | Ключ шифрования секретов бота | `Fernet.generate_key()` |
| `GIGACHAT_CREDENTIALS` | Base64 `client_id:client_secret` для OAuth | `change-me` |
| `STT_PROVIDER` | `stub` / `gigaam` / `salutespeech` | `stub` |
| `VISION_PROVIDER` | `stub` / `tesseract` / `gigachat` / `auto` | `stub` |
| `DOCUMENT_PROVIDER` | `auto` / `pdf` / `docx` / `txt` / `xlsx` / `stub` | `auto` |
| `MAX_API_BASE_URL` | Базовый URL MAX Bot API | `https://platform-api2.max.ru` |
| `MAX_WEBHOOK_BASE_URL` | Публичный HTTPS-адрес для webhook MAX | `https://your-domain.example` |
| `MAX_CA_BUNDLE` | Корень НУЦ Минцифры для TLS `platform-api2.max.ru` | `certs/russian_trusted_root_ca.pem` |
| `MAX_BOT_TOKEN` | Токен общего MAX-бота (пусто — общий бот выключен) | токен из business.max.ru |
| `MAX_WEBHOOK_SECRET` | Секрет webhook общего бота, 5–256 `[A-Za-z0-9_-]` | `my-secret_123` |
| `PORTAL_LINK_EXPIRE_MINUTES` | Срок жизни ссылки-входа из бота на портал | `10080` (7 дней) |

Полный список переменных (локальный запуск и production: `DOMAIN`,
`TRAEFIK_*`, `POSTGRES_*`, `DOCKER_USERNAME`) — в едином
[`.env.example`](.env.example).

## Стек

| Слой | Технологии |
|---|---|
| Backend | FastAPI, Pydantic v2, SQLAlchemy 2.0 async, Alembic |
| БД | PostgreSQL 16 (asyncpg), SQLite (dev/тесты) |
| Очередь | ARQ (Redis), Redis Pub/Sub для WebSocket-событий |
| LLM | GigaChat (OAuth, JSON-schema `response_format`, `temperature=0`) |
| STT | GigaAM, SaluteSpeech, stub (fallback-цепочка) |
| Vision | GigaChat Vision, Tesseract (lang=rus+eng), stub |
| Документы | pypdf, python-docx, PyMuPDF (OCR-фолбэк), openpyxl |
| Frontend | Jinja2 + ванильный JS/CSS (вкладки: обзор, задачи, канбан, финансы, настройки; тема по умолчанию дневная изумрудно-бежевая, ночная — «Матрица»; мобильная адаптация) |
| Деплой | `deploy/docker-compose.yml` за существующим Traefik, multi-stage `deploy/Dockerfile`, GitHub Actions → Docker Hub |
| Тесты и качество | pytest, pytest-asyncio, httpx.AsyncClient, SQLite + PostgreSQL; ruff, GitHub Actions (`test-sqlite`, `test-postgres`) |

## Тесты и качество

- **289 passed, 1 skipped** (SQLite in-memory и PostgreSQL 16).
- CI: `test-sqlite` (ruff + pytest) и `test-postgres` (сервисы postgres+redis,
  `TEST_DB_URL`).
- Покрыто: auth/JWT, CRUD задач, изоляция пользователей, физическое удаление
  (404 после DELETE), «Дать пинка» (`/tasks/stimul`, LLM-промпт дворецкого +
  fallback) и «Дать совет» (`/tasks/advice`, коуч-промпт + fallback),
  WebSocket (события + изоляция), настройки MAX-бота (шифрование, повторный
  PUT), webhook (403/404/400/503, идемпотентность, лимиты 10/20 MB,
  text/image/document/.exe/.xls), STT/LLM fallback + retry, vision, document
  (PDF/DOCX/TXT/XLSX, fallback OCR), worker (ветвление по `message_type`,
  идемпотентность, ошибки, человекочитаемая дата в ответе), общий MAX-бот
  (регистрация/удаление по MAX `user_id`, `display_name` из MAX,
  ссылка-вход `/portal/enter` → вкладка «Задачи», меню команд,
  callback-кнопки, `/tasks`, `/about`, `/stimul`, `/advice`, меню только у
  `/start`, повторный обмен ссылки-входа без блокировки лимитом, IP клиента
  за Traefik), портал (страницы, статика, вкладки, темы, редактирование и
  удаление финансовых операций, настройки промптов), канбан (CRUD карточек,
  колонки, перемещение, изоляция), дедупликация повторных чеков, Redis
  Pub/Sub, graceful shutdown, structured logs.
- В тестах используются `dependency_overrides`, `FakeMaxClient` / `FakePool` /
  `FakeRedis` / stub-провайдеры, `httpx.MockTransport` и `caplog` (секреты и
  транскрипты не попадают в логи) — подробнее в
  [docs/development/testing.md](docs/development/testing.md).
- По умолчанию `tests/conftest.py` поднимает SQLite in-memory (`StaticPool`);
  при заданном `TEST_DB_URL` с `postgresql` таблицы очищаются через
  `TRUNCATE ... RESTART IDENTITY CASCADE`.

```bash
pytest tests -q                                          # SQLite
TEST_DB_URL=postgresql+asyncpg://app:app@localhost:5432/app_test pytest tests -q   # PostgreSQL
```

## Документация

- [docs/index.md](docs/index.md) — навигация по всей документации
- [docs/adr/README.md](docs/adr/README.md) — 19 ADR (архитектурные решения)
- [docs/guides/](docs/guides/) — 10 deep-dive guides (MAX, GigaChat, ARQ,
  WebSocket, идемпотентность, мультитенантность, request_id, STT,
  extraction templates, media + finance)
- [docs/api/](docs/api/) — 7 файлов (6 документов: auth, tasks, kanban,
  settings, webhooks, websocket + README)
- [docs/development/](docs/development/) — 4 файла (setup, testing, code-style,
  adding-feature)
- [docs/operations/](docs/operations/) — 5 файлов (deployment, monitoring,
  troubleshooting, security, backup)
- [docs/user-guide.md](docs/user-guide.md) — руководство для мастера
- [docs/faq.md](docs/faq.md) — частые вопросы
- [docs/VPS_CHECKLIST.md](docs/VPS_CHECKLIST.md) — чек-лист деплоя на VPS

## Ограничения

- **WebSocket auth через `?token=`** — токен может попасть в access-логи;
  осознанный trade-off для MVP (см. ADR-0009).
- **Redis Pub/Sub без гарантии доставки** — портал переподключает WebSocket
  с backoff и перезагружает список задач при каждом событии.
- **Два режима бота:** общий бот на всё приложение (`MAX_BOT_TOKEN`, аккаунт
  портала привязан к MAX `user_id`) и «свой бот у пользователя»
  (`UNIQUE(user_id)` на `max_bots`, см. ADR-0005). Общий бот — для
  демонстрации/портфолио, где аккаунты создаются в чате.
- **XLS не поддерживается** — осознанно (см. ADR-0019): конвертируйте файл в
  XLSX; при попытке бот отвечает `MSG_XLS_UNSUPPORTED`.
- **HTTPS обязателен для webhook MAX** — MAX требует TLS-эндпоинт (Traefik +
  Let's Encrypt).

Полный список — в [docs/faq.md](docs/faq.md) и разделах ADR-0017/0018/0019.

### Известные проблемы / future work

- Redis Pub/Sub без гарантии доставки: при необходимости — Redis Streams или
  outbox-таблица.
- UI портала: Jinja2 + ванильный JS без сборки; дизайн-система и адаптив
  лежат в `static/css/app.css`.
- Интеграционные тесты с реальными MAX/GigaChat/STT не автоматизированы
  (требуют внешних credentials и доступности API).
- `fitz` (PyMuPDF) выдаёт `FutureWarning: The fitz API is deprecated` —
  миграция на `import pymupdf` запланирована, не блокер.

## Лицензия

MIT.