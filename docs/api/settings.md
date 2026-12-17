# Settings API

## TL;DR

Модуль `settings_app` хранит настройки MAX-бота пользователя: `bot_token` и
`webhook_secret` (в БД — зашифрованы Fernet). `GET /settings/max` возвращает
только метаданные (`max_bot_id`, `is_active`, `has_token`), `PUT /settings/max`
валидирует токен через MAX (`getMe`), регистрирует webhook у MAX и сохраняет
настройки. Один пользователь — один бот (`max_bots.user_id` UNIQUE).

## Аутентификация

Bearer JWT. Настройки всегда принадлежат текущему пользователю
(`current_user.id`), чужой бот недоступен.

## Эндпоинты

### GET /settings/max

**Аутентификация:** Bearer JWT
**Описание:** Прочитать состояние настроек бота. Код:
`settings_app/router.py:31–43`.

**Ответ 200** (`MaxBotSettingsRead`, `settings_app/schemas.py:4–9`):

```json
{
  "max_bot_id": "1234567890",
  "is_active": true,
  "has_token": true
}
```

Если бот ещё не настроен, возвращаются значения по умолчанию:

```json
{
  "max_bot_id": null,
  "is_active": false,
  "has_token": false
}
```

Секреты (`bot_token`, `webhook_secret`) в ответе **не возвращаются** —
только флаг `has_token`.

**Ошибки:**

| Код | Когда | Тело |
|---|---|---|
| 401 | Нет/битый токен | `{"detail": "Could not validate credentials"}` |

**Пример curl:**

```bash
curl http://localhost:8000/settings/max \
  -H "Authorization: Bearer <access_token>"
```

Исходный код: `settings_app/router.py`, `settings_app/services.py`, `settings_app/models.py`

---

### PUT /settings/max

**Аутентификация:** Bearer JWT
**Описание:** Сохранить настройки бота. Порядок действий в
`settings_app/services.py::save_bot_settings` (строки 16–54):

1. `max_client.get_me(bot_token)` — валидация токена у MAX;
2. `max_client.set_webhook(bot_token, f"{MAX_WEBHOOK_BASE_URL}/webhooks/max/{user_id}", webhook_secret)`
   — регистрация webhook у MAX;
3. только после успеха — сохранение в `max_bots` (`bot_token_encrypted`,
   `webhook_secret_encrypted` через Fernet, `max_bot_id`, `is_active=True`).

Повторный `PUT` обновляет существующую запись, а не создаёт вторую.

**Тело запроса** (`MaxBotSettingsWrite`, `settings_app/schemas.py:12–14`):

```json
{
  "bot_token": "<токен бота MAX>",
  "webhook_secret": "<секрет webhook>"
}
```

Оба поля обязательны, минимум 1 символ.

**Ответ 200** (`MaxBotSettingsSaved`):

```json
{
  "ok": true
}
```

**Ошибки:**

| Код | Когда | Тело |
|---|---|---|
| 400 | MAX отклонил `bot_token` (`MaxAuthError`, 401/403 от MAX) | `{"detail": "Bot token rejected by MAX"}` |
| 401 | Нет/битый JWT | `{"detail": "Could not validate credentials"}` |
| 422 | Пустые/отсутствующие поля | `{"detail": [...]}` |
| 502 | Прочая ошибка MAX API (`MaxAPIError`, 4xx от MAX) | `{"detail": "MAX API error"}` |
| 503 | MAX API недоступен: сеть/таймаут/5xx (`MaxAPIUnavailable`) | `{"detail": "MAX API is unavailable"}` |

Если валидация токена или `set_webhook` упали — запись в БД не создаётся и
не изменяется.

**Пример curl:**

```bash
curl -X PUT http://localhost:8000/settings/max \
  -H "Authorization: Bearer <access_token>" \
  -H "Content-Type: application/json" \
  -d '{"bot_token": "<bot_token>", "webhook_secret": "<webhook_secret>"}'
```

Исходный код: `settings_app/router.py`, `settings_app/services.py`, `max_integration/client.py`

## Связанные документы

- [README.md](README.md) — обзор API
- [webhooks.md](webhooks.md) — куда MAX присылает события после регистрации
- [../guides/how-max-bot-works.md](../guides/how-max-bot-works.md) — `getMe`, `set_webhook`, секрет
- [../adr/0005-multitenancy-one-bot-per-user.md](../adr/0005-multitenancy-one-bot-per-user.md) — один бот на пользователя
- [../adr/0007-fernet-encryption.md](../adr/0007-fernet-encryption.md) — шифрование токенов
- [../operations/security.md](../operations/security.md) — секреты и ротация
