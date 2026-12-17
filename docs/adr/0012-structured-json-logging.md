# ADR-0012: Structured JSON logging + `request_id`

- **Статус:** Accepted
- **Дата:** 2026-12-17
- **Связанные:** [ADR-0001](0001-fastapi-as-core.md), [../guides/how-request-id-works.md](../guides/how-request-id-works.md), [../operations/monitoring.md](../operations/monitoring.md)

## Контекст

Обработка одного голосового проходит через два процесса (FastAPI webhook и
ARQ-воркер) и несколько стадий (webhook → download → STT → LLM → task →
reply → WS). В текстовых логах uvicorn трудно связать запись из API с
записью из воркера. Также нужно, чтобы секреты и транскрипты не попадали
в логи.

## Решение

JSON-логи с контекстными полями и `request_id` через `ContextVar`:

- `services/logging.py`:
  - `request_id_var: ContextVar[str | None]` (строки 9–11);
  - `JsonFormatter` (строки 23–39) сериализует запись в JSON с полями
    `timestamp`, `level`, `logger`, `event` и дополнительными
    `_EXTRA_FIELDS = ("user_id", "voice_message_id", "task_id", "stage",
    "duration_ms", "request_id")`; `request_id` берётся из `record` или из
    `request_id_var`;
  - `setup_logging()` (строки 42–58) добавляет `StreamHandler(sys.stdout)` с
    `JsonFormatter` в root logger идемпотентно (флаг `_json_app_handler`);
- `main.py:75–83`: middleware на каждый HTTP-запрос генерирует `uuid4()`,
  кладёт в `request_id_var` и `request.state.request_id`, сбрасывает токен
  после ответа;
- `max_integration/webhook.py:200–203`: `request_id` из
  `request.state.request_id` передаётся в ARQ-джоб
  `enqueue_job("process_voice", voice_message.id, request_id)`;
- `worker.py:56–66`: `process_voice` устанавливает `request_id_var` из
  аргумента (и сбрасывает в `finally`), поэтому все логи воркера по этой
  задаче содержат тот же `request_id`;
- `uvicorn.access` остаётся со своим форматом (не смешиваем), логи
  приложения идут через `logging.getLogger(__name__)`.

## Последствия

### Положительные

- Один `request_id` связывает webhook, постановку в очередь и все стадии
  воркера: `grep 'request_id":"abc-123"'` находит всю цепочку.
- Поля `stage`, `voice_message_id`, `task_id`, `user_id` позволяют
  фильтровать логи (`grep stage=stt_failed`).
- `ContextVar` не требует прокидывать `request_id` через все функции.
- Логи пригодны для парсинга и дальнейшей отправки в систему мониторинга.

### Отрицательные

- Логи приложения и `uvicorn.access` в разных форматах.
- `setup_logging()` идемпотентен, но `uvicorn` может переопределить
  конфигурацию root-логгера при старте — настройка вызывается в `lifespan`
  и в `worker.startup`.
- JSON-строки длиннее и хуже читаются глазами без `jq`.

### Нейтральные

- `_EXTRA_FIELDS` — фиксированный список; новые поля нужно добавлять туда
  же, иначе они не попадут в JSON (если не передан `extra`).

## Рассмотренные альтернативы

### Альтернатива A: Обычные текстовые логи uvicorn
- Плюсы: ничего не нужно писать.
- Минусы: нельзя связать API и воркер, нет структуры для фильтрации.
- Почему отклонена: обработка распределена по двум процессам.

### Альтернатива B: `structlog` / `loguru`
- Плюсы: готовые structured-логи, удобные контекстные биндинги.
- Минусы: дополнительная зависимость и API, который нужно изучить;
  для одной задачи достаточно стандартного `logging` + `ContextVar`.
- Почему отклонена: минимум зависимостей; `JsonFormatter` — ~40 строк.

### Альтернатива C: Передавать `request_id` явным аргументом во все функции
- Плюсы: явно и без магии.
- Минусы: шум в сигнатурах, легко забыть.
- Почему отклонена: `ContextVar` + форматтер дают то же без изменения
  сигнатур (кроме границы процесса — ARQ-джоба, где `request_id` передан
  явно).

## Ссылки и связанные документы

- Код: [`services/logging.py`](../../services/logging.py), [`main.py`](../../main.py), [`worker.py`](../../worker.py), [`max_integration/webhook.py`](../../max_integration/webhook.py)
- Документация: Python — [logging.Formatter](https://docs.python.org/3/library/logging.html#logging.Formatter), [contextvars](https://docs.python.org/3/library/contextvars.html); FastAPI — [Middleware](https://fastapi.tiangolo.com/tutorial/middleware/)
- Связанные ADR: [ADR-0001](0001-fastapi-as-core.md)
