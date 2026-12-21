# Как работает ARQ-воркер

## TL;DR

Обработка голосового вынесена в ARQ-воркер (`worker.py`). FastAPI в
`lifespan` создаёт ARQ-пул (`create_pool(RedisSettings.from_dsn(...))`) и
кладёт его в `app.state.arq_pool`; webhook вызывает
`enqueue_job("process_voice", voice_message.id, request_id)`. Воркер
(`arq worker.WorkerSettings`) при старте создаёт engine, `session_factory`,
`httpx.AsyncClient`, `MaxClient`, `GigaChatClient`, `STTProvider`, Redis и
кладёт их в `ctx`. `process_voice` выполняет: идемпотентность → скачивание →
STT → LLM → создание задачи → ответ в MAX → статус в Redis → `PUBLISH
ws:events`. Транзиентные ошибки повторяются до 3 раз (`retry_async`,
`2**attempt`).

## Проблема

Webhook MAX должен отвечать быстро, а обработка занимает секунды (скачивание
файла, STT, LLM). Если обрабатывать в webhook — таймауты, повторные доставки
и дубли. Нужен отдельный процесс-воркер с асинхронной очередью, ретраями и
состоянием (БД/Redis) вне процесса API.

## Как устроено

### Шаг 1: постановка в очередь

- `main.py:39–45`: в `lifespan` создаётся пул:
  `app.state.arq_pool = await create_pool(RedisSettings.from_dsn(settings.redis_url))`;
  при ошибке — warning и `None`.
- `max_integration/webhook.py:188–203`: если `arq_pool is None` → 503;
  иначе `await arq_pool.enqueue_job("process_voice", voice_message.id, request_id)`.
  Третий аргумент `request_id` (из `request.state.request_id`) нужен, чтобы
  логи воркера содержали тот же `request_id` (см.
  [how-request-id-works.md](how-request-id-works.md)).

### Шаг 2: `WorkerSettings` и `ctx`

`worker.py:243–277`:

```python
async def startup(ctx):
    setup_logging()
    engine = create_async_engine(settings.db_url)
    ctx["engine"] = engine
    ctx["session_factory"] = async_sessionmaker(engine, expire_on_commit=False)
    ctx["http_client"] = httpx.AsyncClient(timeout=...)
    ctx["max_client"] = MaxClient(http_client=ctx["http_client"])
    ctx["llm_client"] = GigaChatClient(http_client=ctx["http_client"])
    ctx["stt_provider"] = get_stt_provider(http_client=ctx["http_client"])
    try:
        ctx["redis"] = Redis.from_url(settings.redis_url, decode_responses=True)
    except Exception:
        ctx["redis"] = None


class WorkerSettings:
    functions = [process_voice]
    on_startup = startup
    on_shutdown = shutdown
    redis_settings = RedisSettings.from_dsn(settings.redis_url)
```

`shutdown` закрывает Redis, `httpx.AsyncClient` и dispose-ит engine.

`ctx` — это словарь, который ARQ передаёт в каждую задачу. В тестах вместо
реального воркера собирают такой же словарь вручную (`_ctx` в
`tests/test_stt_llm.py:125–132`) — это и есть «fake ctx».

### Шаг 3: `process_voice`

`worker.py:56–66`:

```python
async def process_voice(
    ctx, voice_message_id: int, request_id: str | None = None
) -> None:
    token = request_id_var.set(request_id) if request_id else None
    try:
        await _process_voice(ctx, voice_message_id)
    finally:
        if token is not None:
            request_id_var.reset(token)
```

Обработка `_process_voice` (`worker.py:69–240`):

1. Достаёт из `ctx`: `session_factory`, `max_client`, `stt_provider`,
   `llm_client`, `redis`.
2. Загружает `VoiceMessage` по id; нет — warning и выход.
3. **Идемпотентность:** `tasks_repository.get_by_voice_message_id` — если
   задача уже есть, выход (`worker.py:84–93`).
4. `settings_services.get_bot_settings(session, voice.user_id)`; бот не
   найден или `is_active=False` → `failed` и выход.
5. `bot_token = decrypt(bot.bot_token_encrypted)`.
6. Скачивание: `retry_async(lambda: max_client.get_file(bot_token, voice.file_id))`.
   Ошибка → `stage=download_failed`, `failed`, `MSG_RETRY`, выход.
7. Размер > 10 МБ (`MAX_FILE_SIZE_BYTES`) → `failed`, `MSG_RETRY`, выход.
8. STT: `stt.transcribe(file_bytes, "audio/ogg")`; `STTUnavailable` →
   `stage=stt_failed`, `failed`, `MSG_RETRY`, выход. Успех →
   `voice.transcript = transcript; await session.commit()` (сохраняем до LLM).
9. LLM: `retry_async(lambda: llm.extract_task(transcript))`; ошибка →
   `stage=llm_failed`, `failed`, `MSG_RETRY`, выход.
10. Создание задачи: `Task(user_id=voice.user_id, voice_message_id=...,
    source=voice, status=open)`; `IntegrityError` → `rollback()` и выход
    (гонка с другим воркером).
11. Ответ в MAX: `MSG_NOT_RECOGNIZED`, если `title == NOT_RECOGNIZED_TITLE`,
    иначе `Задача создана: {title}, срок: {due}`.
12. Статус в Redis: `voice:{max_message_id} = {"status": "done", "task_id": task.id}`.
13. `PUBLISH ws:events`: `build_event(voice.user_id, "task_created", {...})`
    → `redis.publish(WS_CHANNEL, payload)`; ошибки публикации только
    логируются (best-effort).

```mermaid
flowchart TD
    A["process_voice(ctx, id, request_id)"] --> B{"Задача с voice_message_id есть?"}
    B -->|да| Z["выход"]
    B -->|нет| C{"Бот активен?"}
    C -->|нет| F1["failed + выход"]
    C -->|да| D["get_file (retry_async)"]
    D -->|ошибка / >10MB| F2["failed + MSG_RETRY"]
    D --> E["STT transcribe"]
    E -->|STTUnavailable| F3["failed + MSG_RETRY"]
    E --> G["commit transcript"]
    G --> H["LLM extract_task (retry_async)"]
    H -->|ошибка| F4["failed + MSG_RETRY"]
    H --> I["INSERT tasks (UNIQUE voice_message_id)"]
    I -->|IntegrityError| Z
    I --> J["send_message в MAX"]
    J --> K["SET voice:{mid} done"]
    K --> L["PUBLISH ws:events task_created"]
```

### Шаг 4: retry (`services/retry.py`)

- `MAX_ATTEMPTS = 3` (строка 12).
- `retry_async(func, *, max_attempts=3)` (строки 35–58): на каждой попытке
  вызывает `await func()`; при исключении проверяет `is_retryable(exc)`;
  если не retryable или это последняя попытка — пробрасывает; иначе
  `await asyncio.sleep(2**attempt)` (1 с, 2 с) и повторяет.
- `is_retryable(exc)` (строки 15–32): `httpx.TimeoutException`,
  `httpx.ConnectError`, `httpx.ReadError`, `httpx.RemoteProtocolError`,
  `status_code == 429` или `>= 500`, либо атрибут `retryable = True`
  (`LLMUnavailable`, `LLMInvalidResponse`).
- Что **не** ретраится: `STTUnavailable`, `LLMAuthError`, прочие 4xx
  (`LLMError`), `MaxAuthError` (401/403 без `status_code`? — см. ниже
  «Ловушки»).

> Примечание: `MaxAuthError` в `max_integration/client.py` не имеет атрибута
> `status_code`, поэтому `is_retryable(MaxAuthError)` вернёт `False` — токен
> невалиден, повторять бессмысленно. `MaxAPIUnavailable` тоже не имеет
> `status_code` и `retryable`, поэтому для `get_file` он **не** будет
> повторён — > TODO: уточнить у автора, задумано ли это (ожидалось бы
> retryable для сетевых ошибок MAX).

### Шаг 5: запуск локально

```bash
# Терминал 1 — API
uvicorn main:app --reload

# Терминал 2 — воркер
arq worker.WorkerSettings
```

Требуется запущенный Redis (`REDIS_URL`) и БД (`DB_URL`, миграции
`alembic upgrade head`). В Docker — сервис `arq-worker` с командой
`["arq", "worker.WorkerSettings"]` (`deploy/docker-compose.yml`).

## Где в коде

| Файл | Что делает |
|---|---|
| `worker.py` | `process_voice`, `_process_voice`, `startup`, `shutdown`, `WorkerSettings` |
| `services/retry.py` | `retry_async`, `is_retryable` |
| `services/voice_status.py` | `set_voice_status`, `voice_status_key`, TTL 3600 |
| `services/llm.py` | `GigaChatClient`, `LLMClient`, ошибки |
| `services/stt.py` | `STTProvider`, `get_stt_provider` |
| `max_integration/client.py` | `MaxClient.get_file`, `send_message` |
| `max_integration/events.py` | `WS_CHANNEL`, `build_event` |
| `settings_app/services.py` | `get_bot_settings` |
| `tasks_app/repository.py` | `get_by_voice_message_id` |
| `main.py` | создание ARQ-пула в `lifespan` |
| `max_integration/webhook.py` | `enqueue_job("process_voice", ...)` |

## Частые ловушки

- **Ловушка 1:** не запустить воркер отдельно.
  - Почему: webhook только ставит задачу в очередь; без `arq worker.WorkerSettings`
    задачи накапливаются и не обрабатываются.
  - Как избежать: запускать воркер вторым процессом (локально — второй
    терминал, в Docker — сервис `arq-worker`).
- **Ловушка 2:** ожидать, что ошибка MAX при скачивании будет повторена.
  - Почему: `MaxAPIUnavailable`/`MaxAuthError` не имеют атрибутов
    `status_code`/`retryable`, `is_retryable` вернёт `False`.
  - Как избежать: > TODO: уточнить у автора; пока при сбое MAX задача
    завершится `failed` и пользователь получит `MSG_RETRY`.
- **Ловушка 3:** забыть `redis` в `ctx`.
  - Почему: `redis = ctx.get("redis")`; `set_voice_status` при `None`
    возвращает `False`, `PUBLISH` пропускается с warning
    `WS publish skipped: redis unavailable`.
  - Как избежать: в проде Redis обязателен; в тестах передавать `FakeRedis`.
- **Ловушка 4:** `request_id` не передан в `process_voice`.
  - Почему: параметр опциональный (`None`); без него логи воркера не
    свяжутся с webhook.
  - Как избежать: передавать `request_id` в `enqueue_job` (webhook уже так
    делает); в тестах можно передавать явно.
- **Ловушка 5:** `IntegrityError` при `INSERT tasks` трактуется как ошибка.
  - Почему: это гонка двух воркеров с одним `voice_message_id` — штатная
    ситуация; код делает `rollback()` и выходит без ответа пользователю.
  - Как избежать: не менять поведение; тест
    `test_duplicate_max_message_id_webhook_and_worker`.

## Как отладить

- `pytest tests/test_stt_llm.py -v` — воркер: создание задачи, идемпотентность,
  ошибки STT/LLM, retry, секреты в логах.
- `pytest tests/test_worker_events.py -v` — публикация в Redis, subscriber,
  graceful shutdown.
- `arq worker.WorkerSettings` в терминале — видно, какие задачи берутся в
  работу.
- `docker compose -f deploy/docker-compose.yml --env-file deploy/.env logs arq-worker | grep -E 'stage=(stt|llm|download|reply)'`.
- `redis-cli keys 'voice:*'` и `redis-cli get 'voice:<mid>'` — статусы.
- `psql ... -c "SELECT id, voice_message_id, title, status FROM tasks ORDER BY id DESC LIMIT 5;"`.

## Как расширить

- **Новая фоновая задача**: написать `async def my_task(ctx, ...)`, добавить
  её в `WorkerSettings.functions`, ставить через
  `arq_pool.enqueue_job("my_task", ...)`.
- **Новая стадия обработки** (например, уведомление): добавить шаг в
  `_process_voice` после создания задачи, с `try/except` и логированием
  `stage=...`, чтобы сбой не ломал основную цепочку.
- **Другие параметры retry**: изменить `MAX_ATTEMPTS` в `services/retry.py`
  или передать `max_attempts=` в `retry_async`.
- **Напоминания** (по `due_at`): отдельная задача/крон в ARQ (`cron(...)` в
  `WorkerSettings.cron_jobs`) — сейчас не реализовано.

## Связанные документы

- [how-max-bot-works.md](how-max-bot-works.md)
- [how-gigachat-works.md](how-gigachat-works.md)
- [how-stt-works.md](how-stt-works.md)
- [how-idempotency-works.md](how-idempotency-works.md)
- [how-request-id-works.md](how-request-id-works.md)
- [../adr/0003-arq-vs-celery.md](../adr/0003-arq-vs-celery.md)
- [../adr/0004-redis-single-instance.md](../adr/0004-redis-single-instance.md)
- [../adr/0013-503-on-arq-pool-none.md](../adr/0013-503-on-arq-pool-none.md)
- Внешняя документация: ARQ — `https://arq-docs.helpmanual.io/`.
