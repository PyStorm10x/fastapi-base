# Стиль кода и структура модулей

## TL;DR

Каждый доменный модуль (`users_app`, `tasks_app`, `settings_app`,
`max_integration`) разбит на слои: `models.py` (SQLAlchemy), `schemas.py`
(Pydantic), `repository.py` (запросы к БД), `services.py` (бизнес-логика),
`router.py` (HTTP), `dependencies.py` (FastAPI-зависимости). Общие сервисы —
в `services/`. Конвенции: SQLAlchemy 2.0 (`Mapped`/`mapped_column`/`select`),
Pydantic v2 (`ConfigDict`, `model_dump()`), `datetime.now(UTC)` вместо
`utcnow()`, `ruff check . --exclude migrations` в CI. Секреты и транскрипты
не логируются, `print` не используется.

## Структура модуля

Пример — `tasks_app/`:

| Файл | Ответственность |
|---|---|
| `models.py` | ORM-модели и enum (`Task`, `TaskStatus`, `TaskSource`) |
| `schemas.py` | Pydantic-схемы запросов/ответов (`TaskCreate`, `TaskUpdate`, `TaskRead`, `TaskList`) |
| `repository.py` | Функции работы с БД (`list_tasks`, `get_by_id`, `create`, `update`, `get_by_voice_message_id`) — принимают `session` и `user_id` |
| `services.py` | Бизнес-логика поверх репозитория (`create_task`, `update_task`, `soft_delete_task`) |
| `router.py` | FastAPI-роутер `/tasks`: валидация, вызов сервисов, WS-события |
| `dependencies.py` | Зависимости роутера (`get_task_or_404`) |
| `portal.py` | HTML-страницы портала (Jinja2), отдельно от JSON API |
| `websocket.py` | `ConnectionManager`, `/ws/tasks` |

Другие модули устроены так же:

- `users_app/`: `models.py`, `schemas.py`, `repository.py`, `services.py`,
  `router.py`, `dependencies.py`.
- `settings_app/`: `models.py`, `schemas.py`, `services.py`, `router.py`
  (отдельного `repository.py` нет — запросы в `services.py`).
- `max_integration/`: `models.py`, `client.py` (HTTP-клиент MAX),
  `webhook.py` (роутер webhook), `events.py` (Pub/Sub).
- `services/`: `stt.py`, `llm.py`, `crypto.py`, `retry.py`, `logging.py`,
  `voice_status.py` — общие сервисы без роутеров.
- Корень: `main.py`, `worker.py`, `config.py`, `database.py`, `auth.py`,
  `shared.py`, `redis_db.py`.

Куда класть новую фичу:
- новое поле/сущность → `models.py` + Alembic-миграция + `schemas.py`;
- новый запрос к БД → `repository.py` (с `user_id`, если это данные
  пользователя);
- новая логика → `services.py`;
- новый эндпоинт → `router.py`;
- переиспользуемое (STT/LLM/крипто/ретраи) → `services/`.

## Pydantic v2

- Чтение ORM-объекта в схему: `model_config = ConfigDict(from_attributes=True)`
  (`tasks_app/schemas.py:25`).
- Сериализация: `payload.model_dump(exclude_unset=True)`
  (`tasks_app/services.py:25`) — для `PATCH` берутся только переданные поля;
  для WS/JSON — `model_dump(mode="json")` (`tasks_app/router.py:52`).
- Ограничения полей — через `Field`:
  `title: str = Field(min_length=1, max_length=500)`.
- Настройки приложения — `pydantic-settings`: `BaseSettings`,
  `SettingsConfigDict(env_file=".env", extra="ignore")`, валидаторы
  `@field_validator` (`config.py:6–48`).
- Опциональные поля: `str | None = None` (PEP 604), не `Optional[str]`.

## SQLAlchemy 2.0

- Базовый класс — `shared.py::Base(DeclarativeBase)`.
- Модели — типизированные:
  ```python
  id: Mapped[int] = mapped_column(primary_key=True)
  title: Mapped[str] = mapped_column(String(500), nullable=False)
  due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
  ```
- Запросы — через `select(...)` и `await session.scalar(...)` /
  `await session.execute(...)`; не `session.query(...)`.
- Enum-колонки — `SAEnum(..., native_enum=False, values_callable=_enum_values)`
  (`tasks_app/models.py:42–61`) — хранятся строками, переносимы между SQLite
  и PostgreSQL.
- Даты: `DateTime(timezone=True)` и `datetime.now(UTC)`
  (`tasks_app/models.py:64`), **не** `datetime.utcnow()` (deprecated с Python
  3.12 и даёт naive datetime).
- Индексы — в `__table_args__`
  (`Index("ix_tasks_user_status", "user_id", "status")`).
- Миграции — Alembic; для изменения колонок в SQLite используйте
  `op.batch_alter_table` (`migrations/versions/f6b2c5d4e9a3_...py:31`).

## Именование и импорты

- Модули и функции — `snake_case`; классы — `PascalCase`; константы —
  `UPPER_SNAKE_CASE` (`MAX_FILE_SIZE_BYTES`, `VOICE_STATUS_TTL_SECONDS`,
  `WS_CHANNEL`).
- Исключения — с суффиксом `Error` (`EmailAlreadyExistsError`,
  `MaxAuthError`, `STTUnavailable`, `LLMInvalidResponse`).
- Аннотированные зависимости FastAPI — локальные алиасы в роутере:
  `SessionDep = Annotated[AsyncSession, Depends(get_async_session)]`,
  `CurrentUserDep = Annotated[User, Depends(get_current_user)]`
  (`tasks_app/router.py:17–18`).
- Импорты: сначала стандартная библиотека, затем сторонние пакеты, затем
  локальные модули (как в `worker.py:1–26`). Абсолютные импорты от корня
  (`from config import settings`, `from tasks_app import repository`).
- `# noqa: BLE001` — там, где широкий `except Exception` осознанный
  (например, `main.py:43`, `worker.py:52`).

## Ruff

В CI (`ci.yml`) и локально:

```bash
ruff check . --exclude migrations
```

Отдельного конфига `ruff.toml`/`pyproject.toml` в репозитории нет —
используются правила ruff по умолчанию (E/F и др.). `migrations/`
исключается из проверки. Перед PR обязательно `ruff check . --exclude migrations`
должен проходить.

## Что нельзя

- **Секреты в логах**: `bot_token`, `webhook_secret`, `transcript`,
  `JWT_SECRET`, `FERNET_KEY`, `GIGACHAT_CREDENTIALS`. Проверяется тестом
  `test_secrets_not_logged` (`tests/test_stt_llm.py:232`). В логах — только
  имена исключений (`type(exc).__name__`), `stage`, id.
- **`datetime.utcnow()`** — только `datetime.now(UTC)`.
- **`print`** — только `logging.getLogger(__name__)` (JSON-форматтер).
- **Синхронные драйверы/сессии** в async-коде — всё через `async`/`await`.
- **`ON CONFLICT` без учёта диалекта** — используйте переносимый приём
  (`IntegrityError` + `rollback`), как в webhook.
- **Правки кода без миграции**, если меняется схема — Alembic-миграция
  обязательна.
- **Маркетинговые/неопределённые комментарии** — комментарии объясняют
  «почему» (как `# CORS не настраивается: ...` в `main.py:86–88`).

## Связанные документы

- [testing.md](testing.md) — как писать тесты
- [adding-feature.md](adding-feature.md) — walkthrough
- [setup.md](setup.md) — локальный запуск
- [../adr/0002-sqlalchemy-2-async.md](../adr/0002-sqlalchemy-2-async.md)
- [../adr/0012-structured-json-logging.md](../adr/0012-structured-json-logging.md)
- [../contributing.md](../contributing.md)
- Внешняя документация: SQLAlchemy 2.0 —
  `https://docs.sqlalchemy.org/en/20/orm/quickstart.html`; Pydantic v2 —
  `https://docs.pydantic.dev/latest/`; Ruff — `https://docs.astral.sh/ruff/`.
