# Как работает WebSocket и доставка событий

## TL;DR

Воркер — отдельный процесс, поэтому событие о задаче он публикует в Redis
Pub/Sub канал `ws:events` (`build_event`). FastAPI в `lifespan` запускает
`subscriber_loop`, который читает канал, парсит событие (`parse_event`) и
вызывает `ws_manager.publish_local(user_id, event, data)`. `ConnectionManager`
(`tasks_app/websocket.py`) хранит сокеты в `dict[int, set[WebSocket]]` по
`user_id` и шлёт `{"event", "data"}` только сокетам этого пользователя.
Клиент подключается к `/ws/tasks?token=<jwt>`; невалидный токен — close 1008.
Pub/Sub не гарантирует доставку — портал переподключает WebSocket с backoff
и перезагружает данные при каждом событии и при открытии вкладки.

## Проблема

Портал должен узнавать о новых задачах (в том числе созданных воркером из
голосового) без перезагрузки страницы. При этом FastAPI и воркер — разные
процессы: WebSocket-соединения живут в памяти процесса FastAPI, и воркер не
может напрямую вызвать `send_json` для чужого сокета. Нужен мост между
процессами, который не требует держать соединения в Redis.

## Как устроено

### Шаг 1: подключение клиента

`tasks_app/websocket.py:50–73`:

```python
@router.websocket("/ws/tasks")
async def tasks_websocket(websocket: WebSocket, token: str = Query(default="")):
    payload = decode_token(token) if token else None
    subject = payload.get("sub") if payload else None
    try:
        user_id = int(subject) if subject is not None else None
    except (TypeError, ValueError):
        user_id = None
    if user_id is None:
        await websocket.close(code=1008)
        return
    await ws_manager.connect(user_id, websocket)
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        ws_manager.disconnect(user_id, websocket)
```

- `decode_token` (`auth.py:25–29`) — HS256, `JWT_SECRET`; битый/истёкший
  токен → `None`.
- `close(code=1008)` — политика нарушена (невалидная аутентификация).
- Цикл `receive_text()` ничего не обрабатывает — нужен, чтобы обнаружить
  разрыв; при `WebSocketDisconnect` сокет удаляется из менеджера.

### Шаг 2: `ConnectionManager`

`tasks_app/websocket.py:8–45`:

```python
class ConnectionManager:
    def __init__(self) -> None:
        self._connections: dict[int, set[WebSocket]] = {}

    async def connect(self, user_id, websocket):
        await websocket.accept()
        self._connections.setdefault(user_id, set()).add(websocket)

    def disconnect(self, user_id, websocket):
        sockets = self._connections.get(user_id)
        if not sockets:
            return
        sockets.discard(websocket)
        if not sockets:
            self._connections.pop(user_id, None)

    async def publish_local(self, user_id, event, data):
        sockets = list(self._connections.get(user_id, ()))
        if not sockets:
            return
        message = {"event": event, "data": data}
        for websocket in sockets:
            try:
                await websocket.send_json(message)
            except Exception:
                self.disconnect(user_id, websocket)


ws_manager = ConnectionManager()
```

- Один пользователь может иметь несколько вкладок — множество сокетов.
- Ошибка отправки в один сокет удаляет его и не мешает остальным.
- `publish_local` вызывается и из REST-роутеров напрямую (`POST /tasks`,
  `PATCH /tasks/{id}`, `DELETE /tasks/{id}` в `tasks_app/router.py`), и из
  `subscriber_loop` через `_ws_event_handler` (`main.py:30–31`).

### Шаг 3: формат события в Redis

`max_integration/events.py`:

- `WS_CHANNEL = "ws:events"` (строка 10);
- `build_event(user_id, event, data)` (строки 13–19) — JSON
  `{"user_id": int, "event": str, "data": dict}` с `ensure_ascii=False`;
- `parse_event(raw)` (строки 22–38) — валидирует структуру: `user_id` —
  `int`, `event` — `str`, `data` — `dict`; невалидное → `None` (warning
  `invalid ws event payload`).

`user_id` нужен только для маршрутизации в `ConnectionManager`; клиенту он
не пересылается (`publish_local` шлёт `{"event", "data"}`).

### Шаг 4: подписчик в FastAPI

`main.py:34–69` (`lifespan`):

```python
app.state.redis = _create_redis()
app.state.ws_subscriber_task = asyncio.create_task(
    subscriber_loop(app.state.redis, _ws_event_handler, WS_CHANNEL)
)
...
finally:
    task = app.state.ws_subscriber_task
    task.cancel()
    try:
        await asyncio.wait_for(task, timeout=5.0)
    except (TimeoutError, asyncio.CancelledError):
        pass
```

`subscriber_loop` (`max_integration/events.py:56–106`):

- создаёт `pubsub = redis.pubsub()`, `await pubsub.subscribe(channel)`;
- в цикле `get_message(ignore_subscribe_messages=True, timeout=1.0)`;
- сообщения `type == "message"` → `parse_event` → `await handler(user_id,
  event, data)`;
- ошибка `handler` — `logger.error("ws event handler failed: ...")`, цикл
  продолжается;
- ошибка Redis (не `CancelledError`) — `attempt += 1`,
  `delay = min(backoff_base * (2**attempt), max_backoff)` (по умолчанию
  `backoff_base=1.0`, `max_backoff=30.0`), warning
  `Redis subscriber error: ...; reconnect in Xs`, `asyncio.sleep(delay)`;
- `CancelledError` пробрасывается — graceful shutdown;
- в `finally` pubsub закрывается (`aclose` или `close`).

```mermaid
sequenceDiagram
    participant W as ARQ worker
    participant R as Redis ws:events
    participant S as subscriber_loop (FastAPI)
    participant M as ConnectionManager
    participant C as Браузер

    W->>R: PUBLISH build_event(user_id, "task_created", data)
    R-->>S: message
    S->>S: parse_event(data)
    S->>M: publish_local(user_id, event, data)
    M->>C: {"event": "task_created", "data": {...}}
```

### Шаг 5: ограничение Pub/Sub

Pub/Sub не хранит сообщения: если FastAPI был перезапущен или подписчик
отвалился в момент `PUBLISH`, событие потеряно. Это осознанное решение
([ADR-0004](../adr/0004-redis-single-instance.md), README «Ограничения»).
Компенсация в портале (`static/js/portal.js`): WebSocket переподключается с
backoff, а при каждом событии и при переходе на вкладку данные
перезагружаются через REST (`loadAll`).

## Где в коде

| Файл | Что делает |
|---|---|
| `tasks_app/websocket.py` | `ConnectionManager`, `ws_manager`, роутер `/ws/tasks`, проверка `?token=` |
| `max_integration/events.py` | `WS_CHANNEL`, `build_event`, `parse_event`, `subscriber_loop` |
| `main.py` | `lifespan`: Redis-клиент, задача `subscriber_loop`, отмена при shutdown; `_ws_event_handler` |
| `worker.py` | `PUBLISH ws:events` после создания задачи (строки 218–240) |
| `tasks_app/router.py` | `publish_local` для `task_created`/`task_updated` |
| `static/js/portal.js` | WebSocket-клиент с backoff и перезагрузка данных по событиям |
| `templates/portal.html` | Оболочка портала (вкладки, контейнер `#view`) |

## Частые ловушки

- **Ловушка 1:** ждать, что событие гарантированно придёт.
  - Почему: Pub/Sub без хранения; при отключённом подписчике событие
    теряется.
  - Как избежать: перезагружать данные через REST при каждом событии и при
    открытии вкладки; при необходимости — Redis Streams/outbox (future work
    в README).
- **Ловушка 2:** ожидать, что клиент получит поле `user_id`.
  - Почему: `publish_local` отправляет `{"event", "data"}`; `user_id` — во
    внутреннем формате Redis.
  - Как избежать: не использовать `user_id` на клиенте; изоляция уже
    обеспечена на сервере по множеству сокетов.
- **Ловушка 3:** не обработать close 1008 на клиенте.
  - Почему: при истёкшем токене сервер закрывает соединение с кодом 1008,
    клиент не узнает причину.
  - Как избежать: в `onclose` проверять `e.code === 1008` и редиректить на
    `/login` (пример в [../api/websocket.md](../api/websocket.md)).
- **Ловушка 4:** запустить несколько экземпляров FastAPI и ждать, что
  события из REST-роутеров дойдут до всех сокетов.
  - Почему: `ConnectionManager` — in-memory в каждом процессе. События,
    опубликованные через Redis Pub/Sub (из воркера), получат все экземпляры
    API (у каждого свой `subscriber_loop`) и разошлют своим сокетам. Но
    `ws_manager.publish_local(...)` из `tasks_app/router.py` (`POST/PATCH/DELETE
    /tasks`) работает только в том процессе, который обработал запрос: сокеты
    других экземпляров его не получат.
  - Как избежать: держать один `api`-контейнер (как в
    `deploy/docker-compose.yml`) или публиковать REST-события тоже через
    Redis Pub/Sub.

## Как отладить

- `pytest tests/test_tasks.py -k websocket -v` — приём `task_created` и
  изоляция между пользователями.
- `pytest tests/test_worker_events.py -k publishes_to_redis_and_subscriber` —
  цепочка `PUBLISH → subscriber_loop → publish_local`.
- `pytest tests/test_worker_events.py -k subscriber_survives_redis_error` —
  reconnect после ошибки Redis.
- `pytest tests/test_worker_events.py -k graceful_shutdown` — отмена
  подписчика без ошибок.
- `docker compose -f deploy/docker-compose.yml --env-file deploy/.env logs api | grep -E 'ws event|Redis subscriber'`.
- `redis-cli SUBSCRIBE ws:events` — посмотреть события в реальном времени
  (откроет подписку в терминале; Ctrl+C для выхода).

## Как расширить

- **Новое событие**: в месте изменения данных вызвать `build_event(user_id,
  "my_event", data)` и `redis.publish(WS_CHANNEL, payload)` (из воркера)
  или `ws_manager.publish_local(user_id, "my_event", data)` (из API).
- **Гарантированная доставка**: заменить Pub/Sub на Redis Streams с
  consumer group или outbox-таблицу (см. README «Известные проблемы»).
- **Другая аутентификация WS**: cookie или одноразовый ticket (см.
  [ADR-0009](../adr/0009-websocket-auth-query-param.md)).
- **Проверка токена при истечении**: периодически перепроверять `exp` в
  открытом соединении и закрывать с 1008.

## Связанные документы

- [../api/websocket.md](../api/websocket.md) — контракт и пример JS-клиента
- [how-idempotency-works.md](how-idempotency-works.md)
- [how-request-id-works.md](how-request-id-works.md)
- [../adr/0004-redis-single-instance.md](../adr/0004-redis-single-instance.md)
- [../adr/0009-websocket-auth-query-param.md](../adr/0009-websocket-auth-query-param.md)
- [../adr/0011-jinja2-htmx-no-spa.md](../adr/0011-jinja2-htmx-no-spa.md)
- Внешняя документация: FastAPI — `https://fastapi.tiangolo.com/advanced/websockets/`;
  Redis Pub/Sub — `https://redis.io/docs/latest/develop/interact/pubsub/`.
