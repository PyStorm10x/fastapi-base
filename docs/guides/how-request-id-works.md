# Как работает `request_id` и JSON-логи

## TL;DR

Middleware в `main.py` генерирует `uuid4()` на каждый HTTP-запрос и кладёт
его в `ContextVar` `request_id_var` (`services/logging.py`). `JsonFormatter`
добавляет значение `request_id_var` в каждую JSON-запись лога. Webhook
передаёт `request_id` в ARQ-джоб `process_voice(..., request_id)`, воркер
устанавливает тот же `ContextVar` — поэтому вся цепочка «webhook → воркер»
ищется одним `grep 'request_id":"<uuid>"'`.

## Проблема

Обработка одного голосового проходит через два процесса (FastAPI и
ARQ-воркер) и несколько стадий (`received` → `download` → `stt` → `llm` →
`reply` → `ws`). В обычных текстовых логах uvicorn записи из API и воркера
не связаны: невозможно понять, какие строки относятся к одному запросу.
Нужно:
- уникально помечать каждый запрос;
- автоматически добавлять метку во все логи обработки;
- передать метку через границу процесса (ARQ).

## Как устроено

### Шаг 1: `ContextVar` и форматтер

`services/logging.py:9–39`:

```python
request_id_var: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "request_id", default=None
)

_EXTRA_FIELDS = (
    "user_id",
    "voice_message_id",
    "task_id",
    "stage",
    "duration_ms",
    "request_id",
)


class JsonFormatter(logging.Formatter):
    def format(self, record):
        payload = {
            "timestamp": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "event": record.getMessage(),
        }
        for field in _EXTRA_FIELDS:
            value = getattr(record, field, None)
            if value is None and field == "request_id":
                value = request_id_var.get()
            if value is not None:
                payload[field] = value
        if record.exc_info:
            payload["exc_info"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False, default=str)
```

**Что такое `ContextVar`.** Это переменная из стандартного модуля
`contextvars`, значение которой привязано к текущему контексту выполнения
(асинхронной задаче/потоку). Разные запросы в одном процессе видят разные
значения, не мешая друг другу: выставил `request_id_var.set(...)` в
обработчике — и оно доступно во всех `await` внутри этого обработчика, но не
в соседнем запросе. После обработки значение сбрасывается через
`reset(token)`.

`setup_logging()` (`services/logging.py:42–58`):
- идемпотентна: если у root-логгера уже есть handler с флагом
  `_json_app_handler`, повторно не добавляет;
- добавляет `StreamHandler(sys.stdout)` с `JsonFormatter`;
- уровень — `level or settings.log_level or "INFO"`;
- `uvicorn.access` не переопределяется (свой формат).

### Шаг 2: middleware в FastAPI

`main.py:75–83`:

```python
@app.middleware("http")
async def request_id_middleware(request: Request, call_next):
    request_id = str(uuid4())
    token = request_id_var.set(request_id)
    request.state.request_id = request_id
    try:
        return await call_next(request)
    finally:
        request_id_var.reset(token)
```

- новый `uuid4()` на каждый HTTP-запрос;
- `request.state.request_id` — чтобы другие части (webhook) могли взять
  значение явно;
- `reset(token)` в `finally` — не «залипает» между запросами.

### Шаг 3: передача в ARQ-джоб

`max_integration/webhook.py:200–203`:

```python
request_id = getattr(request.state, "request_id", None)
await arq_pool.enqueue_job("process_voice", voice_message.id, request_id)
```

`request_id` — третий аргумент задачи (после `ctx` и `voice_message_id`).
ARQ сериализует аргументы в Redis; воркер получает строку.

### Шаг 4: установка в воркере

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

Все `logger.info/error/warning` внутри `_process_voice` (стадии `stt_start`,
`stt_done`, `llm_start`, `llm_done`, `reply_sent`, ошибки) форматируются
`JsonFormatter` и получают тот же `request_id`. Если `request_id` не передан
(например, старый джоб или прямой вызов в тесте) — поле в лог не попадёт.

### Шаг 5: дополнительные поля

В `_EXTRA_FIELDS` также входят `user_id`, `voice_message_id`, `task_id`,
`stage`, `duration_ms`. Сейчас код в основном включает идентификаторы в
текст сообщения (`"voice_message_id=%s stage=stt_done ..."`), а
`request_id` попадает в JSON автоматически из `ContextVar`. Поля из
`_EXTRA_FIELDS` попадут в JSON, только если переданы в `extra={...}` при
вызове логгера (или установлены как атрибуты `LogRecord`), как в тесте
`test_json_formatter_fields_and_request_id`.

```mermaid
sequenceDiagram
    participant C as Клиент / MAX
    participant MW as middleware main.py
    participant WH as webhook
    participant Q as ARQ / Redis
    participant W as worker.py
    participant L as JsonFormatter

    C->>MW: HTTP-запрос
    MW->>MW: request_id = uuid4(); request_id_var.set(...)
    MW->>WH: call_next
    WH->>L: logger.info("webhook ... stage=received")
    L-->>L: payload.request_id = request_id_var.get()
    WH->>Q: enqueue_job("process_voice", voice.id, request_id)
    MW->>MW: finally: request_id_var.reset(token)
    Q->>W: process_voice(ctx, voice.id, request_id)
    W->>W: request_id_var.set(request_id)
    W->>L: logger.info("voice_message_id=... stage=stt_done")
    L-->>L: payload.request_id = тот же uuid
```

## Где в коде

| Файл | Что делает |
|---|---|
| `services/logging.py` | `request_id_var`, `_EXTRA_FIELDS`, `JsonFormatter`, `setup_logging` |
| `main.py` | middleware `request_id_middleware`; `setup_logging()` в `lifespan` |
| `max_integration/webhook.py` | берёт `request.state.request_id`, передаёт в `enqueue_job` |
| `worker.py` | `process_voice` устанавливает/сбрасывает `request_id_var`; `setup_logging()` в `startup` |
| `tests/test_worker_events.py` | `test_json_formatter_fields_and_request_id` |

## Частые ловушки

- **Ловушка 1:** не вызвать `reset(token)`.
  - Почему: значение `ContextVar` останется в контексте, и следующие записи
    могут получить чужой `request_id`.
  - Как избежать: всегда `try/finally` с `reset` (как в middleware и
    `process_voice`).
- **Ловушка 2:** искать `request_id` в тексте сообщения.
  - Почему: он не в строке `event`, а в отдельном JSON-поле.
  - Как избежать: `docker compose -f deploy/docker-compose.yml --env-file deploy/.env logs api | grep '"request_id":"<uuid>"'`
    (или `jq 'select(.request_id=="...")'`).
- **Ловушка 3:** ждать `request_id` в логах uvicorn access.
  - Почему: `uvicorn.access` остаётся со своим форматом.
  - Как избежать: смотреть логи приложения (logger `main`,
    `max_integration`, `worker`, `services`).
- **Ловушка 4:** забыть передать `request_id` в `enqueue_job` при
  добавлении новой задачи.
  - Почему: в воркере `request_id` опциональный, без него связь с webhook
    теряется.
  - Как избежать: передавать `request.state.request_id` третьим аргументом
    (как в `webhook.py:202`).
- **Ловушка 5:** ожидать, что поля `stage`/`user_id`/`task_id` попадут в JSON
  автоматически из текста сообщения.
  - Почему: `JsonFormatter` берёт их только из `record` (переданы через
    `extra=...`) или из `request_id_var` для `request_id`.
  - Как избежать: передавать `extra={"stage": "..."}` (или парсить текст
    сообщения grep-ом).

## Как отладить

- `pytest tests/test_worker_events.py -k json_formatter -v` — форматтер
  добавляет `request_id` из `ContextVar`.
- `docker compose -f deploy/docker-compose.yml --env-file deploy/.env logs api | grep 'stage=enqueued'` — найти `request_id` по
  `voice_message_id`.
- `docker compose -f deploy/docker-compose.yml --env-file deploy/.env logs arq-worker | grep '"request_id":"<uuid>"'` — вся
  цепочка стадий воркера по одному запросу.
- `docker compose -f deploy/docker-compose.yml --env-file deploy/.env logs api | grep '"level":"ERROR"'` — все ошибки API.
- `docker compose -f deploy/docker-compose.yml --env-file deploy/.env logs api | jq 'select(.request_id=="<uuid>")'` — если
  установлен `jq`.

## Как расширить

- **Новое поле в JSON-логах**: добавить имя в `_EXTRA_FIELDS`
  (`services/logging.py:13–20`) и передавать его через `extra={...}`.
- **`duration_ms`**: замерять время стадии в воркере и передавать
  `extra={"duration_ms": ...}`.
- **Отправка логов во внешнюю систему** (Loki/ELK): заменить/добавить
  handler в `setup_logging()`; JSON уже готов к парсингу.
- **`request_id` для фоновых задач без HTTP**: генерировать `uuid4()`
  самостоятельно и класть в `request_id_var` (как делает `process_voice`).

## Связанные документы

- [../adr/0012-structured-json-logging.md](../adr/0012-structured-json-logging.md)
- [../adr/0001-fastapi-as-core.md](../adr/0001-fastapi-as-core.md)
- [how-arq-works.md](how-arq-works.md)
- [how-max-bot-works.md](how-max-bot-works.md)
- [../operations/monitoring.md](../operations/monitoring.md)
- [../operations/troubleshooting.md](../operations/troubleshooting.md)
- Внешняя документация: Python —
  `https://docs.python.org/3/library/contextvars.html`,
  `https://docs.python.org/3/library/logging.html#logging.Formatter`;
  FastAPI — `https://fastapi.tiangolo.com/tutorial/middleware/`.
