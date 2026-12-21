# WebSocket API

## TL;DR

`WS /ws/tasks?token=<jwt>` — соединение для получения событий о задачах
пользователя. Аутентификация — JWT в query-параметре (осознанный trade-off,
см. [ADR-0009](../adr/0009-websocket-auth-query-param.md)). Сервер держит
соединения в `ConnectionManager` (`dict[user_id, set[WebSocket]]`) и шлёт
события только сокетам своего `user_id`; источник событий — Redis Pub/Sub
канал `ws:events`. Входящие сообщения от клиента игнорируются (используются
лишь для обнаружения разрыва).

## Аутентификация

- `?token=<access_token>` — тот же JWT, что выдаёт `POST /auth/login`.
- Токен декодируется `auth.py::decode_token`; из `sub` берётся `user_id`.
- Если токен пуст/битый/истёк/без `sub` — сервер закрывает соединение с
  кодом **1008** (`tasks_app/websocket.py:57–66`).
- Токен может попасть в access-логи — см. [../operations/security.md](../operations/security.md).

## Формат событий

Каждое сообщение сервера — JSON:

```json
{
  "event": "<имя события>",
  "data": { ... }
}
```

Поле `user_id` в сообщении клиенту не передаётся — оно есть только во
внутреннем формате Redis Pub/Sub (`build_event` в
`max_integration/events.py:13–19`), а `ConnectionManager.publish_local`
отправляет `{"event": event, "data": data}` (`tasks_app/websocket.py:37`).

### `task_created`

Публикуется в двух случаях:
- из воркера после создания задачи из голосового (`worker.py:221–236`) —
  `data`: `id`, `user_id`, `title`, `status`, `source`, `due_at`,
  `created_at`;
- из `POST /tasks` (`tasks_app/router.py:49–53`) — `data` =
  `TaskRead.model_dump(mode="json")` (полный набор полей `TaskRead`).

Пример (из воркера):

```json
{
  "event": "task_created",
  "data": {
    "id": 42,
    "user_id": 1,
    "title": "Позвонить Ивану",
    "status": "open",
    "source": "voice",
    "due_at": "2026-12-19T15:00:00+00:00",
    "created_at": "2026-12-18T10:00:00+00:00"
  }
}
```

### `task_updated`

Публикуется из `PATCH /tasks/{task_id}`; `data` = полный `TaskRead`
(`model_dump(mode="json")`).

### `task_deleted`

Публикуется из `DELETE /tasks/{task_id}`; `data` = `{"id": <task_id>}`.
Задача удалена физически, в архиве не остаётся.

### `voice_status`

Спецификация упоминает событие `voice_status`, но в текущем коде через
WebSocket оно **не публикуется**: статус обработки голосового хранится
только в Redis по ключу `voice:{max_message_id}` (TTL 1 час,
`services/voice_status.py`) и в БД (`voice_messages.transcript`,
`tasks`). > TODO: уточнить у автора, планируется ли событие `voice_status`
в WS.

## Поведение соединения

- После подключения сервер заходит в цикл `await websocket.receive_text()`
  (`tasks_app/websocket.py:70–73`) — текст от клиента не обрабатывается;
  нужен только для своевременного обнаружения `WebSocketDisconnect`.
- При разрыве соединение удаляется из `ConnectionManager`.
- Ошибка отправки в конкретный сокет (например, закрытый) приводит к его
  удалению из набора (`publish_local`, строки 38–42) и не ломает рассылку
  остальным.
- Доставка событий идёт через Redis Pub/Sub, который **не гарантирует
  доставку**: если подписчик FastAPI был отключён в момент `PUBLISH`,
  событие теряется. Портал компенсирует это переподключением WebSocket с
  backoff (`static/js/portal.js`) и перезагрузкой данных при каждом событии
  и при открытии вкладки — см.
  [ADR-0004](../adr/0004-redis-single-instance.md).

## Пример клиента (JS)

```javascript
const token = localStorage.getItem("access_token");
const proto = location.protocol === "https:" ? "wss:" : "ws:";
const ws = new WebSocket(`${proto}//${location.host}/ws/tasks?token=${encodeURIComponent(token)}`);

ws.onmessage = (e) => {
  const msg = JSON.parse(e.data);
  if (["task_created", "task_updated", "task_deleted"].includes(msg.event)) {
    // перезагрузить данные портала (в portal.js — debounce + loadAll)
    scheduleReload();
  }
};

ws.onclose = (e) => {
  if (e.code === 1008) {
    // Токен невалиден/истёк — перейти на /login
    location.href = "/login";
  }
};
```

## Как проверить

- Тест `tests/test_tasks.py::test_websocket_receives_task_created` — событие
  доходит до клиента.
- Тест `tests/test_tasks.py::test_websocket_isolated_between_users` — чужой
  пользователь событие не получает.
- Тест `tests/test_worker_events.py::test_worker_publishes_to_redis_and_subscriber_calls_publish_local`
  — цепочка `PUBLISH → subscriber_loop → publish_local`.

## Связанные документы

- [README.md](README.md) — обзор API
- [tasks.md](tasks.md) — эндпоинты, порождающие события
- [../guides/how-websocket-works.md](../guides/how-websocket-works.md) — внутреннее устройство
- [../guides/how-multitenancy-works.md](../guides/how-multitenancy-works.md) — изоляция по `user_id`
- [../adr/0004-redis-single-instance.md](../adr/0004-redis-single-instance.md)
- [../adr/0009-websocket-auth-query-param.md](../adr/0009-websocket-auth-query-param.md)
