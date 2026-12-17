# ADR-0005: Мультитенантность — один пользователь = один MAX-бот

- **Статус:** Accepted
- **Дата:** 2026-12-17
- **Связанные:** [ADR-0007](0007-fernet-encryption.md), [../guides/how-multitenancy-works.md](../guides/how-multitenancy-works.md), [../api/webhooks.md](../api/webhooks.md)

## Контекст

У каждого пользователя портала (мастера/менеджера) должен быть собственный
MAX-бот: сообщения из MAX одного пользователя не должны попадать в задачи
другого. Нужно понять, как связать входящий webhook с пользователем, если
MAX присылает только событие сообщения.

## Решение

Модель данных: **один пользователь — один MAX-бот**.

- В `max_bots` колонка `user_id` имеет `unique=True` (`settings_app/models.py:13–15`).
  Повторный `PUT /settings/max` не создаёт вторую запись, а обновляет
  существующую (`settings_app/services.py:35–50`).
- Webhook приходит на `POST /webhooks/max/{user_id}` (`max_integration/webhook.py:67`):
  `user_id` определяется по сегменту URL, бот ищется через
  `settings_services.get_bot_settings(session, user_id)` (`verify_max_secret`,
  строки 33–34).
- Все запросы REST фильтруются по `user_id` из JWT (`get_current_user`,
  `users_app/dependencies.py:21–38`):
  - `tasks_app/repository.py::list_tasks` добавляет условие
    `Task.user_id == user_id` (строка 14);
  - `tasks_app/repository.py::get_by_id` — `Task.id == task_id,
    Task.user_id == user_id` (строка 35);
  - `tasks_app/dependencies.py::get_task_or_404` возвращает 404, если задача
    чужая (поэтому чужая задача неотличима от несуществующей);
  - `settings_app/services.py::get_bot_settings` — `MaxBot.user_id == user_id`.
- `voice_messages` тоже хранит `user_id` (`max_integration/models.py:13–15`),
  и воркер создаёт задачу с `user_id=voice.user_id` (`worker.py:179`).
- WebSocket: `ConnectionManager` хранит соединения в `dict[int, set[WebSocket]]`
  по `user_id`, а события из Redis содержат `user_id`, поэтому чужой сокет
  событие не получит (`tasks_app/websocket.py:17`, `main.py:30–31`).

## Последствия

### Положительные

- Изоляция на уровне БД-запросов: забыть `user_id` в новом запросе — ошибка
  видна по тестам изоляции (`tests/test_tasks.py::test_user_a_cannot_see_user_b_tasks`,
  `tests/test_settings.py::test_user_a_cannot_change_user_b_settings`).
- Простая модель: не нужна таблица «пользователи бота» или роли.
- Webhook URL самодостаточен: `user_id` в пути, бот определяется по нему.

### Отрицательные

- Один пользователь не может подключить двух ботов (осознанное ограничение,
  README «Ограничения»).
- `404` на webhook при несуществующем `user_id` раскрывает существование
  пользователя — осознанный trade-off для MVP.
- Если пользователь удалит/пересоздаст бота, `user_id` в URL остаётся тем же,
  но `bot_token`/`webhook_secret` нужно обновить через `PUT /settings/max`.

### Нейтральные

- Уникальность `user_id` в `max_bots` дублирует проверку в сервисе
  (`get_bot_settings` → `existing`), но защищает от гонки на уровне БД.

## Рассмотренные альтернативы

### Альтернатива A: Один общий бот на всё приложение, привязка по chat_id
- Плюсы: одна настройка для всех, проще администрирование.
- Минусы: пользователь портала не владеет ботом; сопоставление MAX-пользователя
  с пользователем портала нужно делать вручную; все видят одного бота.
- Почему отклонена: требование продукта — независимый бот у каждого
  пользователя.

### Альтернатива B: Много ботов на пользователя (без UNIQUE)
- Плюсы: гибкость.
- Минусы: webhook URL должен включать `bot_id`, усложняется UI настроек и
  выбор бота при обработке; непонятно, какой бот отвечает на голосовое.
- Почему отклонена: для MVP избыточно.

### Альтернатива C: Webhook без `user_id` в URL, определение по `secret`/`token`
- Плюсы: URL не раскрывает `user_id`.
- Минусы: нужно искать бота по секрету в БД (нельзя индексировать
  зашифрованное значение), перебор всех ботов; `404`-семантика размывается.
- Почему отклонена: сложнее и медленнее; trade-off с 404 осознанно принят.

## Ссылки и связанные документы

- Код: [`settings_app/models.py`](../../settings_app/models.py), [`settings_app/services.py`](../../settings_app/services.py), [`max_integration/webhook.py`](../../max_integration/webhook.py), [`tasks_app/repository.py`](../../tasks_app/repository.py), [`tasks_app/dependencies.py`](../../tasks_app/dependencies.py), [`users_app/dependencies.py`](../../users_app/dependencies.py), [`tasks_app/websocket.py`](../../tasks_app/websocket.py), [`max_integration/models.py`](../../max_integration/models.py)
- Документация: FastAPI — [Dependencies](https://fastapi.tiangolo.com/tutorial/dependencies/)
- Связанные ADR: [ADR-0007](0007-fernet-encryption.md), [ADR-0008](0008-idempotency-voice-message-id.md), [ADR-0009](0009-websocket-auth-query-param.md)
