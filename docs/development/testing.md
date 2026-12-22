# Тестирование

## TL;DR

Тесты лежат в `tests/` (49 тестов в 6 файлах). `tests/conftest.py` даёт
фикстуры `db_engine` и `client` (SQLite in-memory по умолчанию или PostgreSQL
при `TEST_DB_URL`), автоподмену `FERNET_KEY` через `test_fernet_key`.
Внешние сервисы подменяются через `app.dependency_overrides` (`get_async_session`,
`get_max_client`) и fake-объектами (`FakeMaxClient`, `FakePool`, `FakeRedis`,
`StubProvider`, `StubLLMClient`). Запуск: `pytest tests -v`; один тест —
`pytest tests/test_webhook.py -k duplicate -v`.

## Запуск

```bash
# Все тесты на SQLite in-memory
pytest tests -v

# Против PostgreSQL (как в CI)
TEST_DB_URL=postgresql+asyncpg://app:app@localhost:5432/app_test pytest tests -v

# Один файл / один тест
pytest tests/test_tasks.py -v
pytest tests/test_webhook.py -k duplicate_creates_single_voice_message -v

# Линтер (как в CI)
ruff check . --exclude migrations
```

`tests/pytest.ini`:

```ini
[pytest]
asyncio_mode = auto
pythonpath = ..
```

`asyncio_mode = auto` — async-тесты пишутся просто как `async def test_...`
без декоратора `@pytest.mark.asyncio`. `pythonpath = ..` — чтобы из `tests/`
были видны модули корня (`main`, `worker`, `tasks_app`, ...).

## `tests/conftest.py`: фикстуры

| Фикстура | Что делает |
|---|---|
| `test_fernet_key` (`autouse=True`) | Подставляет свежий валидный ключ в `settings.fernet_key` через `monkeypatch` — тесты не зависят от `.env` |
| `db_engine` | SQLite in-memory (`sqlite+aiosqlite://`, `StaticPool`, `check_same_thread=False`): `create_all` до теста, `drop_all` после. Если `IS_POSTGRES` — один engine на сессию тестов (`NullPool`), схема создаётся один раз, после каждого теста `TRUNCATE ... RESTART IDENTITY CASCADE` |
| `client` | Подменяет `get_async_session` через `app.dependency_overrides` на фабрику поверх `db_engine`; отдаёт `httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test")`; в `finally` чистит `dependency_overrides` |

Выбор БД (`tests/conftest.py:20–21`):

```python
TEST_DB_URL = os.getenv("TEST_DB_URL")
IS_POSTGRES = bool(TEST_DB_URL and TEST_DB_URL.startswith("postgresql"))
```

CI (`.github/workflows/ci.yml`) гоняет два job'а: `test-sqlite` (ruff + pytest)
и `test-postgres` (сервисы postgres + redis, `TEST_DB_URL`,
`REDIS_URL`).

## Моки и подмены

| Что подменяем | Как | Где |
|---|---|---|
| Сессия БД | `app.dependency_overrides[get_async_session]` | `tests/conftest.py:81–85` |
| `MaxClient` в API | `app.dependency_overrides[get_max_client] = lambda: fake` | `tests/test_settings.py:33–44`, `tests/test_bot_accounts.py` |
| `MaxClient` в воркере | `FakeMaxClient` в `ctx["max_client"]` (методы `get_file`, `send_message`) | `tests/test_stt_llm.py:32–46`, `tests/test_worker_events.py:119–124` |
| ARQ-пул | `app.state.arq_pool = FakePool()` (запоминает `jobs`) | `tests/test_webhook.py:10–15`, фикстура `pool` (строки 83–92) |
| Redis в webhook | `app.state.redis = FakeRedis()` / `BrokenRedis()` | `tests/test_stt_llm.py:49–62`, `tests/test_worker_events.py:57–67,81–83` |
| STT | `StubProvider`, `FailingSTT` (наследник `STTProvider`) | `tests/test_stt_llm.py:65–67` |
| LLM | `StubLLMClient`, `FlakyLLM` (список ошибок, счётчик `calls`) | `tests/test_stt_llm.py:70–84` |
| Паузы retry | `monkeypatch.setattr(retry_module.asyncio, "sleep", no_sleep)` (autouse `no_sleep`) | `tests/test_stt_llm.py:87–92` |
| HTTP к MAX API | `httpx.MockTransport` | `tests/test_stt_llm.py:246–264` |
| Pub/Sub | `FakePubSub`, `FakeSubscriberRedis`, `FakePublisherRedis` | `tests/test_worker_events.py:23–67` |
| WebSocket | `_FakeWebSocket` / `FakeWS` (`accept`, `send_json`, список `messages`) | `tests/test_tasks.py:155–163`, `tests/test_worker_events.py:70–78` |
| Время `create_pool` | `monkeypatch.setattr(main, "create_pool", ...)` | `tests/test_worker_events.py:279–301` |

### Тест webhook

В `tests/test_webhook.py` есть фабрики update:
- `_voice_update(mid="msg-1", token="tok-1", size=None, attachment_type="audio")`
  — минимальный `message_created` с аудио-вложением;
- `_text_update(mid=...)` — сообщение без вложений;
- `_headers(secret)` — заголовок `X-Max-Bot-Api-Secret` или пустой dict.

Фикстура `bot_user` (строки 63–80) регистрирует пользователя и создаёт
`MaxBot` с зашифрованными `bot-token`/`hook-secret`. Фикстура `pool`
подставляет `FakePool` в `app.state.arq_pool`.

### Тест воркера (`process_voice`)

`worker_env` создаёт `User`, `MaxBot`, `VoiceMessage(id=1)` и возвращает
`session_factory`. `_ctx(...)` собирает «fake ctx» — тот же словарь, что
делает `worker.startup`:

```python
ctx = {
    "session_factory": factory,
    "max_client": FakeMaxClient(),
    "stt_provider": StubProvider(),
    "llm_client": StubLLMClient(),
    "redis": FakeRedis(),
}
await worker.process_voice(ctx, 1)
```

`process_voice` вызывается напрямую, без ARQ. `request_id` можно передать
третьим аргументом (`tests/test_stt_llm.py:165` вызывает без него).

### Тест WebSocket

Два подхода:
- `tests/test_tasks.py:108–152`: `TestClient(app)` + `with
  client.websocket_connect(f"/ws/tasks?token={token}")` — синхронный тест с
  временной SQLite-БД (`tmp_path`), токен создаётся
  `create_access_token("1", 60)`.
- `tests/test_tasks.py` (`test_websocket_isolated_between_users`): напрямую
  `ConnectionManager` с `_FakeWebSocket` — проверка изоляции между
  пользователями.

## Покрытие: 290 passed, 1 skipped (291 тест)

| Файл | Кол-во | Что покрыто |
|---|---|---|
| `tests/test_auth.py` | 7 | Регистрация 201/409, логин 200/401, `/auth/me` 200/401 (без токена, битый токен) |
| `tests/test_settings.py` | 14+ | `PUT /settings/max` (валидация, 400, 503, повторный PUT, изоляция пользователей), `GET` скрывает секреты, `encrypt/decrypt` roundtrip, `GET/PUT /settings/template` (`task_finance` по умолчанию, 422 для скрытых `task`/`finance`), `GET/PUT /settings/prompts` (дефолты, валидация лимитов, изоляция) |
| `tests/test_tasks.py` | 12+ | CRUD задач, изоляция (чтение/изменение), физическое удаление (404 после DELETE), WS `task_created`, изоляция WS, `DELETE /tasks/{id}/finance/{index}` (пересчёт, удаление `finance`, сохранение `task_finance`), `PATCH /tasks/{id}/finance/{index}` (частичное редактирование, валидация, 404/422, изоляция, пересчёт `title`) |
| `tests/test_kanban.py` | 5 | `/kanban` (401 без токена, колонки по умолчанию, CRUD карточек, переиндексация при перемещении, переименование колонок, валидация 422, изоляция пользователей, каскадное удаление карточек аккаунта) |
| `tests/test_stimul.py` | 14 | `GET /tasks/stimul` (401, пустой аккаунт, задачи + финансы, LLM-промпт дворецкого с ограничением 3 абзацев, fallback при ошибке LLM), `GET /tasks/advice` (401, пустой аккаунт, задачи + финансы, LLM-промпт коуча), `build_stimul_text`/`build_advice_text`, пользовательские промпты и лимиты символов (`stimul_max_chars`, `advice_max_chars`) |
| `tests/test_extraction_templates.py` | 15+ | Реестр 6 шаблонов, JSON-схемы, дедупликация `FinanceItem`, маппинг `task_finance` (задача/финансы/оба), воркер по шаблонам, пропуск дубля чека по `file_id`/`transcript` |
| `tests/test_webhook.py` | 11 | 403 (нет/неверный секрет, неактивный бот), 404 (нет бота), 400 (невалидный JSON), валидный голос → запись + `enqueue_job`, дубликат → одна `voice_messages`, 503 при `arq_pool=None` + повтор, лимит 10 МБ, игнор текста и чужого `update_type` |
| `tests/test_stt_llm.py` | 12 | Stub детерминирован, `is_retryable`, `FallbackProvider`, `process_voice` (создание задачи и ответ), идемпотентность, `STTUnavailable`, LLM 5xx ×3 → `failed`, `LLMInvalidResponse` → повтор и успех, `GigaChatClient.generate` (промпты + temperature), секреты не в логах, `MaxClient` использует `Authorization` и не `access_token`, сквозной дубль webhook+воркер |
| `tests/test_worker_events.py` | 6 | `PUBLISH → subscriber → publish_local`, subscriber переживает ошибку Redis, дубликат webhook с существующей задачей не ставит в очередь, Redis недоступен в webhook → всё равно enqueue, graceful shutdown без ошибок, `JsonFormatter` + `request_id` |
| `tests/test_bot_accounts.py` | 23+ | Общий MAX-бот: проверка секрета (403/404), `bot_started`/`/start` → аккаунт + логин/пароль + кнопка-ссылка + `display_name` из MAX, повторный `/start` без дубля, вход по логину/паролю, `POST /auth/portal-link` (повторный обмен ссылки не блокируется лимитом регистрации, rate limit учитывает `X-Real-Ip` за прокси) и запрет ссылки как Bearer, `/portal/enter`, `/delete` с подтверждением и каскадным удалением, `/reset_password`, `/stimul` и callback `stimul`, `/tasks` и callback `tasks` (сортировка от старых к новым, формат строки), `/about` и callback `about`, кнопка «Задачи» вместо «Аккаунт», текст без регистрации, голосовое → `enqueue_job`, ошибка отправки не роняет webhook, групповой чат игнорируется, `setup_global_bot` (webhook + меню с `tasks`/`about`), выбор общего токена в воркере |
| `tests/test_portal_ui.py` | 6 | Страницы `/portal`, `/portal/tasks`, `/login`, `/register`, `/portal/enter` (редирект на `/portal#tasks`); статика `/static/css/app.css`, `/static/js/portal.js`, `/static/js/auth.js`; диалог «Дать совет» и дневная тема по умолчанию; защита от коллизии `name="id"` в форме канбана (`name="card_id"`, `getAttribute("id")`) |
| `tests/conftest.py` | — | Фикстуры (`test_fernet_key` — не тест, а autouse-фикстура) |

## Как добавить новый тест

1. Выбрать файл по модулю (`test_auth.py`, `test_tasks.py`, ...) или создать
   `tests/test_<feature>.py`.
2. Если нужен HTTP-клиент — использовать фикстуру `client` (из
   `conftest.py`); она уже подменяет сессию БД.
3. Если нужен прямой доступ к БД — взять `db_engine` и
   `async_sessionmaker(db_engine, expire_on_commit=False)`.
4. Если тест трогает внешний сервис — подменить через
   `app.dependency_overrides` (для API) или fake в `ctx` (для воркера).
5. Шаблон:

```python
async def test_my_feature_returns_expected(client):
    await client.post(
        "/auth/register",
        json={"email": "me@example.com", "password": "secret123"},
    )
    login = await client.post(
        "/auth/login",
        data={"username": "me@example.com", "password": "secret123"},
    )
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

    response = await client.get("/tasks", headers=headers)
    assert response.status_code == 200
    assert response.json() == {"items": [], "total": 0}
```

6. Запустить точечно: `pytest tests/test_my_feature.py -v`, затем весь
   набор и `ruff check . --exclude migrations`.

## Частые ловушки

- **Ловушка 1:** тест зависит от `.env` или реального `FERNET_KEY`.
  - Почему: фикстура `test_fernet_key` подставляет свой ключ, но если
    вызывать `Fernet` напрямую без `settings` — можно поймать невалидный
    ключ из `.env`.
  - Как избежать: шифровать/расшифровывать только через
    `services.crypto`.
- **Ловушка 2:** забыть очистить `app.state.arq_pool` / `dependency_overrides`.
  - Почему: состояние `app` — глобальное для процесса pytest, утечёт в
    соседние тесты.
  - Как избежать: `try/finally` в фикстурах (как `pool` и `fake_max`).
- **Ловушка 3:** тест зелёный на SQLite, падает на PostgreSQL.
  - Почему: диалект-специфичные вещи (`TRUNCATE ... CASCADE`,
    `batch_alter_table`, ограничения).
  - Как избежать: прогонять `TEST_DB_URL=... pytest tests -v` перед PR.
- **Ловушка 4:** реальные паузы retry замедляют тесты.
  - Почему: `retry_async` спит `2**attempt`.
  - Как избежать: autouse-фикстура `no_sleep` в `test_stt_llm.py` патчит
    `asyncio.sleep`; в новых файлах с retry — делать так же.
- **Ловушка 5:** тест обращается к настоящему MAX/GigaChat.
  - Почему: нужны внешние credentials и сеть, тесты станут нестабильными.
  - Как избежать: `FakeMaxClient`/`StubLLMClient`/`httpx.MockTransport`.

## Связанные документы

- [setup.md](setup.md) — локальный запуск
- [code-style.md](code-style.md) — конвенции
- [adding-feature.md](adding-feature.md) — walkthrough с тестом
- [../adr/0010-postgresql-vs-sqlite.md](../adr/0010-postgresql-vs-sqlite.md)
- [../guides/how-idempotency-works.md](../guides/how-idempotency-works.md)
- [../guides/how-request-id-works.md](../guides/how-request-id-works.md)
- [../operations/troubleshooting.md](../operations/troubleshooting.md)
- Внешняя документация: pytest — `https://docs.pytest.org/en/stable/`;
  pytest-asyncio — `https://pytest-asyncio.readthedocs.io/`;
  httpx ASGITransport — `https://www.python-httpx.org/async/#calling-into-web-applications`.
