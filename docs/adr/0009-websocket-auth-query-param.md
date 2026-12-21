# ADR-0009: WebSocket-аутентификация через `?token=<jwt>`

- **Статус:** Accepted
- **Дата:** 2026-12-17
- **Связанные:** [ADR-0004](0004-redis-single-instance.md), [../api/websocket.md](../api/websocket.md), [../guides/how-websocket-works.md](../guides/how-websocket-works.md), [../operations/security.md](../operations/security.md)

## Контекст

Портал подключается к `/ws/tasks`, чтобы получать события о новых и
изменённых задачах. WebSocket-соединение из браузера не позволяет
произвольно задать заголовок `Authorization` (в стандартном `new WebSocket()`
нет headers). Нужен способ передать JWT, чтобы `ConnectionManager` знал,
каким `user_id` слать события.

## Решение

JWT передаётся в query-параметре: `/ws/tasks?token=<jwt>`.

- Роутер `tasks_app/websocket.py:50–73`:
  `token: str = Query(default="")`; токен декодируется
  `decode_token(token)` (`auth.py:25–29`, HS256, `JWT_SECRET`), из `sub`
  берётся `user_id`; если токен отсутствует/битый/без `sub` — соединение
  закрывается с кодом `1008` (`websocket.close(code=1008)`).
- Декодированный `user_id` передаётся в `ws_manager.connect(user_id, websocket)`.
- Осознанный trade-off зафиксирован в README («Ограничения») и в комментарии
  кода (`tasks_app/websocket.py:54–56`): токен может попасть в access-логи
  прокси/сервера. Для продакшена рекомендуется cookie или заголовок
  `Authorization`.

## Последствия

### Положительные

- Работает из браузера без отдельного handshake-эндпоинта и без cookie.
- Минимум кода: один `Query`-параметр и `decode_token`.
- Тот же формат JWT, что и для REST (`create_access_token`), — единая
  аутентификация.

### Отрицательные

- **Токен может попасть в логи** (access-логи Traefik/uvicorn, история
  браузера, Referer). Осознанно принято для MVP.
- Токен нельзя отозвать до истечения `JWT_EXPIRE_MINUTES` (нет blacklist).
- При истечении токена открытое WebSocket-соединение не перепроверяется —
  оно живёт до закрытия; новый коннект с истёкшим токеном получит `1008`.

### Нейтральные

- `ConnectionManager` — in-memory (`dict[int, set[WebSocket]]`), поэтому при
  нескольких экземплярах API события одного процесса не дойдут до сокетов
  другого (сейчас API — один контейнер).

## Рассмотренные альтернативы

### Альтернатива A: Токен в cookie
- Плюсы: не попадает в URL/логи, браузер шлёт автоматически.
- Минусы: нужна настройка cookie (HttpOnly, Secure, SameSite) и CSRF-защита
  для REST; фронтенд-портал сейчас хранит токен в `localStorage`
  (`static/js/portal.js`, `static/js/auth.js`).
- Почему отклонена: потребовала бы переделки аутентификации портала.

### Альтернатива B: Заголовок `Authorization` в WebSocket
- Плюсы: токен не в URL.
- Минусы: браузерный `WebSocket` API не поддерживает кастомные заголовки;
  пришлось бы использовать cookie или нестандартный клиент.
- Почему отклонена: технически недоступно из браузера.

### Альтернатива C: Отдельный одноразовый ticket-эндпоинт
- Плюсы: короткоживущий токен в URL, не JWT.
- Минусы: дополнительный эндпоинт и хранилище тикетов (Redis/БД), больше
  кода и тестов.
- Почему отклонена: избыточно для MVP; см. README «future work».

### Альтернатива D: `Sec-WebSocket-Protocol` для передачи токена
- Плюсы: не в URL.
- Минусы: нестандартное использование субпротокола, сложнее клиент и
  сервер.
- Почему отклонена: сложнее и менее очевидно для junior-разработчика.

## Ссылки и связанные документы

- Код: [`tasks_app/websocket.py`](../../tasks_app/websocket.py), [`auth.py`](../../auth.py), [`main.py`](../../main.py)
- Документация: FastAPI — [WebSockets](https://fastapi.tiangolo.com/advanced/websockets/); MDN — [WebSocket API](https://developer.mozilla.org/en-US/docs/Web/API/WebSocket), [Close codes](https://developer.mozilla.org/en-US/docs/Web/API/CloseEvent/code)
- Связанные ADR: [ADR-0004](0004-redis-single-instance.md)
