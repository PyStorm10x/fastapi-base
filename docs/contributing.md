# Как контрибьютить

## TL;DR

Если проект публичный: fork → ветка `feature/...` → коммиты → PR, в котором
проходят `pytest tests -q` и `ruff check . --exclude migrations` (как в CI).
Стиль кода — [development/code-style.md](development/code-style.md), новый
функционал — по примеру [development/adding-feature.md](development/adding-feature.md).
Архитектурные решения фиксируются ADR по шаблону в `docs/adr/` (следующий
номер — 0016). Если меняется API/поведение — обновляются и документы в
`docs/`. Если проект пока не публичный — см. раздел в конце.

## Ветки и коммиты

- Основная ветка — `main` (на неё настроен CI при `push`, а также на
  `pull_request` — `.github/workflows/ci.yml`).
- Ветка под задачу: `feature/<короткое-имя>` (например,
  `feature/complete-task-endpoint`), для исправлений — `fix/<имя>`.
- Коммит-сообщения — коротко и по делу, в императиве, можно с префиксом
  (`feat:`, `fix:`, `docs:`, `test:`), например:
  - `feat: add PATCH /tasks/{id}/complete`
  - `fix: handle IntegrityError in webhook`
  - `docs: describe ARQ worker retry`
- Один PR — одна логическая задача; не смешивайте рефакторинг и фичу.

## Что должно пройти перед PR

Локально (те же проверки, что в CI):

```bash
# 1. Линтер
ruff check . --exclude migrations

# 2. Тесты на SQLite (быстро)
pytest tests -q

# 3. Тесты на PostgreSQL (если есть доступный PostgreSQL)
TEST_DB_URL=postgresql+asyncpg://app:app@localhost:5432/app_test pytest tests -q
```

CI (`.github/workflows/ci.yml`) — два job'а:

| Job | Что делает |
|---|---|
| `test-sqlite` | `pip install -r requirements.txt`, `ruff check . --exclude migrations`, `pytest tests -q` |
| `test-postgres` | сервисы `postgres:16-alpine` и `redis:7-alpine`, `TEST_DB_URL`, `REDIS_URL`, `pytest tests -q` |

Оба job'а должны быть зелёными. Если добавляете тест, который требует Redis
или PostgreSQL — убедитесь, что он не ломает SQLite-job (см.
[development/testing.md](development/testing.md)).

## Стиль кода

Кратко: структура модуля `models/schemas/repository/services/router/dependencies`,
SQLAlchemy 2.0 (`Mapped`, `select`, `datetime.now(UTC)`), Pydantic v2
(`ConfigDict`, `model_dump()`), секреты и транскрипты не логируются, `print`
не используется. Полностью — [development/code-style.md](development/code-style.md).

## Как добавить фичу

Пошаговый walkthrough на конкретном примере (эндпоинт → сервис → тест →
документация) — [development/adding-feature.md](development/adding-feature.md).

Короткий чек-лист:

1. Решить, нужен ли ADR (меняется архитектура/модель данных/технология —
   нужен; расширение существующего эндпоинта — нет).
2. Код: `models.py` (+ миграция Alembic, если меняется схема) →
   `schemas.py` → `repository.py` → `services.py` → `router.py`.
3. Тесты: позитивный сценарий + изоляция пользователей + краевые случаи.
4. Документация: соответствующий файл в `docs/api/`, `docs/guides/`,
   `docs/operations/` и т.д.
5. `pytest` и `ruff` зелёные.

## Как добавить ADR

ADR — иммутабельная запись решения. Правила:

- Следующий свободный номер: сейчас заняты `0001`–`0015`, следующий —
  `0016`.
- Имя файла: `docs/adr/0016-<краткое-имя>.md` (kebab-case).
- Шаблон — в `DOCS_PROMPT.md` (раздел 4.1) и по образцу существующих,
  например [adr/0003-arq-vs-celery.md](adr/0003-arq-vs-celery.md):
  - `# ADR-XXXX: <Название>`
  - `- **Статус:** Accepted` (или `Proposed`)
  - `- **Дата:** YYYY-MM-DD`
  - `- **Связанные:** ...`
  - `## Контекст` — что болело, какие ограничения
  - `## Решение` — что решили, конкретные классы/таблицы/эндпоинты/ключи
  - `## Последствия` — Положительные / Отрицательные / Нейтральные
  - `## Рассмотренные альтернативы` — конкретные варианты с плюсами, минусами
    и причиной отклонения (не «можно было иначе»)
  - `## Ссылки` — код, официальная документация конкретным разделом,
    связанные ADR
- Если решение позже пересматривается — **не редактировать** старый ADR:
  создать новый со статусом `Supersedes ADR-XXXX`, а в старом поменять
  статус на `Superseded by ADR-YYYY`.
- Добавить строку в таблицу индекса [adr/README.md](adr/README.md).

## Как обновить документацию

Если изменение затрагивает поведение, обновите все затронутые документы:

| Изменение | Что обновить |
|---|---|
| Новый/изменённый эндпоинт | `docs/api/<модуль>.md`, при необходимости `docs/api/README.md` (карта, коды ошибок) |
| Новое поле/статус/таблица | `docs/architecture.md` (если меняет картину), `docs/api/*`, guide по теме |
| Новый механизм/интеграция | `docs/guides/how-*.md`, возможно новый ADR |
| Новая переменная окружения | `docs/development/setup.md`, `docs/operations/security.md`, `docs/operations/deployment.md`, `.env.example` (код) |
| Новый шаг деплоя/бэкапа | `docs/operations/*`, `docs/VPS_CHECKLIST.md` |
| Новый тест-паттерн | `docs/development/testing.md` |
| Изменение ограничений | `docs/faq.md`, `docs/operations/security.md`, `README.md` (раздел «Ограничения») |

Правила для документов:

- язык — русский, технические термины можно английские с переводом при первом
  упоминании;
- ссылки — относительные (проверять, что файл существует);
- не выдумывать: цитировать реальный код с указанием файла и строк;
- в конце каждого документа — раздел «Связанные документы»;
- если что-то неясно — `> TODO: уточнить у автора`, а не догадка.

## Code review: на что смотрим

- **Безопасность:** нет секретов/транскриптов в логах, все запросы к данным
  пользователя фильтруются по `user_id`, новые внешние вызовы не логируют
  токены.
- **Идемпотентность:** новые обработчики webhook/очереди не создают дублей;
  учитываются UNIQUE-ограничения.
- **Асинхронность:** нет блокирующих sync-вызовов в async-коде; сессии
  закрываются; ошибки внешних сервисов классифицированы (retryable или нет).
- **Тесты:** есть позитивный сценарий и тест изоляции/краевого случая;
  тесты не ходят в реальные сервисы.
- **Миграции:** изменения схемы сопровождаются Alembic-миграцией, работающей
  на PostgreSQL (и переносимой на SQLite, где применимо).
- **Документация:** обновлены затронутые файлы в `docs/`.

## Пока не принимаем PR, но...

Если проект пока не публичный и PR не принимаются — используйте этот
документ как внутренний регламент: изменения оформляйте в отдельной ветке,
проходите `pytest`/`ruff`, фиксируйте решения в ADR и обновляйте `docs/`.
Пошаговый пример изменения — [development/adding-feature.md](development/adding-feature.md).

## Связанные документы

- [development/code-style.md](development/code-style.md)
- [development/testing.md](development/testing.md)
- [development/adding-feature.md](development/adding-feature.md)
- [development/setup.md](development/setup.md)
- [adr/README.md](adr/README.md)
- [index.md](index.md)
- [README.md](../README.md)
- Внешняя документация: GitHub Flow — `https://docs.github.com/en/get-started/using-github/github-flow`;
  Ruff — `https://docs.astral.sh/ruff/`.
