# Как работает мультитенантность

## TL;DR

Есть два режима:

- **Общий MAX-бот** (`MAX_BOT_TOKEN`): один бот на всё приложение. Аккаунт
  портала привязан к MAX `user_id` (`users.max_user_id`, UNIQUE): один
  MAX-пользователь = один аккаунт. Webhook — `POST /webhooks/max`; для
  сообщения пользователя `user_id` портала находится по
  `sender.user_id` / `callback.user.user_id`, дальше все запросы к задачам
  фильтруются по этому `user_id`.
- **Свой бот у пользователя**: «один пользователь портала = один MAX-бот»
  (`max_bots.user_id` UNIQUE), `user_id` берётся из JWT в REST-запросах
  (`get_current_user`) и из сегмента URL в webhook
  (`/webhooks/max/{user_id}`).

Все запросы к задачам и настройкам фильтруются по `user_id` в
репозиториях; чужая задача возвращает `404`. WebSocket-соединения и события
из Redis тоже привязаны к `user_id`. Изоляция проверяется тестами.

## Проблема

На одном инстансе работают много пользователей (мастеров/менеджеров), у
каждого — свой MAX-бот, свои голосовые и свои задачи. Нужно гарантировать:
- пользователь A не видит и не может изменить задачи пользователя B;
- webhook от бота A не создаёт задачи у B;
- WebSocket-события A не приходят сокетам B;
- настройки MAX-бота A не перезаписываются через запрос B.

## Как устроено

### Шаг 1: модель данных

- `users` — `id`, `email` (UNIQUE; для аккаунтов из общего бота здесь
  хранится логин `max<user_id>`), `hashed_password`, `max_user_id` (UNIQUE,
  NULL для аккаунтов, созданных через `/register`), `max_chat_id`
  (`users_app/models.py`).
- `max_bots` — `user_id` с `unique=True` и FK на `users.id`
  (`settings_app/models.py:13–15`). Один пользователь — максимум одна строка.
- `voice_messages` — `user_id` FK + index (`max_integration/models.py:13–15`).
- `tasks` — `user_id` FK + index (`tasks_app/models.py:30–32`), плюс
  составные индексы `ix_tasks_user_status`, `ix_tasks_user_due`.

### Шаг 2: REST — `user_id` из JWT

`users_app/dependencies.py:21–38`:

```python
async def get_current_user(token, session) -> User:
    payload = decode_token(token)
    if payload is None:
        raise _credentials_exception
    subject = payload.get("sub")
    ...
    user_id = int(subject)
    user = await repository.get_by_id(session, user_id)
    if user is None:
        raise _credentials_exception
    return user
```

Все защищённые эндпоинты принимают `current_user: CurrentUserDep` и передают
`current_user.id` в репозиторий/сервис.

- `tasks_app/repository.py::list_tasks` (строки 7–28): условие
  `Task.user_id == user_id` всегда в `conditions`.
- `tasks_app/repository.py::get_by_id` (строки 31–37):
  `Task.id == task_id, Task.user_id == user_id` → чужая задача не находится.
- `tasks_app/dependencies.py::get_task_or_404` (строки 8–16): если не
  найдена — `404 Task not found`. Чужая задача неотличима от несуществующей
  (не раскрываем, что она есть).
- `settings_app/services.py::get_bot_settings` (строки 9–13):
  `MaxBot.user_id == user_id`; `save_bot_settings` обновляет только строку
  этого пользователя (`existing = await get_bot_settings(session, user_id)`).

### Шаг 3: webhook — `user_id` из URL

`POST /webhooks/max/{user_id}` (`max_integration/webhook.py:67`). `user_id` —
path-параметр; по нему ищется бот (`verify_max_secret` → `get_bot_settings`),
и этот же `user_id` записывается в `VoiceMessage.user_id` (строка 153). Воркер
создаёт задачу с `user_id=voice.user_id` (`worker.py:179`).

URL webhook формируется при `PUT /settings/max`:
`f"{webhook_base_url.rstrip('/')}/webhooks/max/{user_id}"`
(`settings_app/services.py:32`). Секрет сверяется с секретом именно этого
бота.

### Шаг 4: WebSocket — изоляция по `user_id`

- При подключении `user_id` берётся из JWT (`tasks_app/websocket.py:57–62`).
- `ConnectionManager._connections: dict[int, set[WebSocket]]` — сокеты
  разложены по `user_id` (`websocket.py:17`).
- `publish_local(user_id, ...)` шлёт только сокетам переданного `user_id`
  (`websocket.py:31–42`).
- Воркер публикует событие с `user_id=voice.user_id` (`worker.py:221–223`);
  `subscriber_loop` передаёт `payload["user_id"]` в `_ws_event_handler`
  (`main.py:30–31`).

### Шаг 5: тесты изоляции

| Тест | Что проверяет |
|---|---|
| `tests/test_tasks.py::test_user_a_cannot_see_user_b_tasks` | Список A пуст, `GET /tasks/{id_B}` → 404 |
| `tests/test_tasks.py::test_user_a_cannot_modify_user_b_task` | `PATCH`/`DELETE` чужой задачи → 404 |
| `tests/test_settings.py::test_user_a_cannot_change_user_b_settings` | `PUT /settings/max` от A не меняет бота B |
| `tests/test_tasks.py::test_websocket_isolated_between_users` | `publish_local(1, ...)` не доходит до сокета пользователя 2 |

## Что было бы при утечке

- Если бы `get_current_user` не проверял `sub`/пользователя или роутер
  передавал в репозиторий не `current_user.id`, а `task_id` без фильтра —
  пользователь A мог бы читать/менять задачи B (IDOR).
- Если бы `list_tasks` не добавлял `Task.user_id == user_id` — список
  показывал бы задачи всех пользователей.
- Если бы `verify_max_secret` искал бота не по `user_id` из URL, а по
  первому попавшемуся — webhook одного бота мог бы писать `voice_messages`
  другому пользователю.
- Если бы `ConnectionManager` хранил один общий список сокетов —
  `task_created` уходил бы всем подключённым.

## Где в коде

| Файл | Что делает |
|---|---|
| `settings_app/models.py` | `MaxBot.user_id` UNIQUE |
| `settings_app/services.py` | `get_bot_settings`, `save_bot_settings` по `user_id` |
| `max_integration/webhook.py` | `user_id` из URL, `verify_max_secret`, запись `VoiceMessage.user_id` |
| `tasks_app/repository.py` | фильтрация `Task.user_id == user_id` |
| `tasks_app/dependencies.py` | `get_task_or_404` (404 для чужих) |
| `users_app/dependencies.py` | `get_current_user` (JWT → пользователь) |
| `tasks_app/websocket.py` | `dict[user_id, set[WebSocket]]` |
| `worker.py` | `Task(user_id=voice.user_id, ...)`, событие с `voice.user_id` |

## Частые ловушки

- **Ловушка 1:** добавить новый запрос в репозиторий без условия
  `user_id == ...`.
  - Почему: легко забыть, и данные «протекут» между пользователями.
  - Как избежать: писать тест изоляции для каждого нового эндпоинта; все
    методы `tasks_app/repository.py` принимают `user_id` (кроме
    `get_by_voice_message_id` — он внутренний, для идемпотентности).
- **Ловушка 2:** вернуть `403` на чужую задачу.
  - Почему: `403` подтверждает, что задача существует (утечка информации).
  - Как избежать: `get_task_or_404` возвращает `404`.
- **Ловушка 3:** использовать `user_id` из тела запроса вместо
  `current_user.id`.
  - Почему: клиент может подставить чужой id.
  - Как избежать: `user_id` всегда берётся из JWT (REST) или URL + секрет
    (webhook).
- **Ловушка 4:** ожидать, что можно подключить второго бота тому же
  пользователю.
  - Почему: `max_bots.user_id` UNIQUE; `PUT /settings/max` обновляет
    существующую запись.
  - Как избежать: это ограничение продукта (README «Ограничения»); для
    нескольких ботов потребуется миграция и изменение webhook-URL.

## Как отладить

- `pytest tests/test_tasks.py -k "cannot_see or cannot_modify" -v`
- `pytest tests/test_settings.py -k cannot_change_user_b -v`
- `pytest tests/test_tasks.py -k websocket_isolated_between_users -v`
- `psql ... -c "SELECT user_id, count(*) FROM max_bots GROUP BY 1 HAVING count(*) > 1;"`
  — не должно быть строк (ограничение UNIQUE).
- `psql ... -c "SELECT id, user_id, title FROM tasks ORDER BY id DESC LIMIT 10;"`
  — проверить, что `user_id` соответствует владельцу.

## Как расширить

- **Роли/команды** (несколько пользователей на одного бота): потребуется
  таблица членства и проверка доступа вместо простого `user_id ==`.
- **Несколько ботов на пользователя**: убрать UNIQUE, добавить `bot_id` в
  URL webhook, выбирать бота при обработке.
- **Общие задачи**: добавить `visibility`/`team_id` и учитывать в условиях
  репозитория.

## Связанные документы

- [../adr/0005-multitenancy-one-bot-per-user.md](../adr/0005-multitenancy-one-bot-per-user.md)
- [../adr/0007-fernet-encryption.md](../adr/0007-fernet-encryption.md)
- [../adr/0009-websocket-auth-query-param.md](../adr/0009-websocket-auth-query-param.md)
- [how-max-bot-works.md](how-max-bot-works.md)
- [how-websocket-works.md](how-websocket-works.md)
- [../api/tasks.md](../api/tasks.md)
- [../api/settings.md](../api/settings.md)
