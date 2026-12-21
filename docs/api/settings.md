# Settings API

## TL;DR

Модуль `settings_app` хранит настройки MAX-бота пользователя (режим «свой бот
у пользователя»): `bot_token` и `webhook_secret` (в БД — зашифрованы
Fernet). `GET /settings/max` возвращает только метаданные (`max_bot_id`,
`is_active`, `has_token`), `PUT /settings/max` валидирует токен через MAX
(`getMe`), регистрирует webhook у MAX и сохраняет настройки. Один
пользователь — один бот (`max_bots.user_id` UNIQUE).

Общий MAX-бот портала (`MAX_BOT_TOKEN` / `MAX_WEBHOOK_SECRET` в `.env`)
через этот API не настраивается: он регистрируется при старте приложения
(`setup_global_bot`), а аккаунты создаются в чате (`/start`). См.
[webhooks.md](webhooks.md) и [guides/how-max-bot-works.md](../guides/how-max-bot-works.md).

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
`settings_app/services.py::save_bot_settings`:

1. `max_client.get_me(bot_token)` — `GET {MAX_API_BASE_URL}/me` с заголовком
   `Authorization: <bot_token>`; из ответа берётся `user_id` → `max_bot_id`;
2. `max_client.set_webhook(bot_token, f"{MAX_WEBHOOK_BASE_URL}/webhooks/max/{user_id}", webhook_secret)`
   — `POST {MAX_API_BASE_URL}/subscriptions` с `url`, `secret` и
   `update_types=["message_created"]`;
3. только после успеха — сохранение в `max_bots` (`bot_token_encrypted`,
   `webhook_secret_encrypted` через Fernet, `max_bot_id`, `is_active=True`).

Повторный `PUT` обновляет существующую запись, а не создаёт вторую.

Токен берётся на `https://business.max.ru/self` → «Чат-боты» → «⋮» →
«Настройки» (или в «MAX для бизнеса» → «Получить токен»). В `.env` токен и
секрет не хранятся — только в БД зашифрованными.

**Тело запроса** (`MaxBotSettingsWrite`, `settings_app/schemas.py`):

```json
{
  "bot_token": "<токен бота MAX>",
  "webhook_secret": "<секрет webhook>"
}
```

`bot_token` — непустая строка; `webhook_secret` — 5–256 символов
`[A-Za-z0-9_-]` (ограничение MAX API). Пробелы по краям обрезаются.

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
| 422 | Пустые/отсутствующие поля или `webhook_secret` не 5–256 символов `[A-Za-z0-9_-]` | `{"detail": [...]}` |
| 502 | Прочая ошибка MAX API (`MaxAPIError`: 4xx или `200 {"success": false}`) | `{"detail": "MAX API error"}` |
| 503 | MAX API недоступен: сеть/таймаут/5xx или TLS (`MaxAPIUnavailable`) | `{"detail": "MAX API is unavailable"}` |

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

---

### GET /settings/template

**Аутентификация:** Bearer JWT
**Описание:** Текущий шаблон извлечения пользователя и список доступных
шаблонов. Код: `settings_app/router.py` (`read_template_settings`),
`settings_app/services.py::get_extraction_template`,
`list_available_templates`.

**Ответ 200** (`TemplateRead`, `settings_app/schemas.py`):

```json
{
  "current": "task_finance",
  "available": [
    {
      "name": "task_finance",
      "title_ru": "Задачи и финансы",
      "json_schema": {"properties": {"title": {"title": "Title", "type": ["string", "null"]}}, "required": ["title", "description", "due_at", "assignee"], "type": "object"}
    },
    {
      "name": "crm_activity",
      "title_ru": "CRM-активность",
      "json_schema": {"...": "..."}
    },
    {
      "name": "field_report",
      "title_ru": "Полевой отчёт",
      "json_schema": {"...": "..."}
    },
    {
      "name": "shift_handover",
      "title_ru": "Передача смены",
      "json_schema": {"...": "..."}
    }
  ]
}
```

`current` — значение `users.extraction_template` (по умолчанию
`task_finance`). `available` не содержит скрытых шаблонов `task` и `finance`:
для пользователя они объединены в `task_finance` (бот сам различает задачу,
финансовую операцию и комбинацию). `json_schema` — `model_json_schema()`
соответствующей Pydantic-модели.

**Ошибки:**

| Код | Когда | Тело |
|---|---|---|
| 401 | Нет/битый токен | `{"detail": "Could not validate credentials"}` |

**Пример curl:**

```bash
curl http://localhost:8000/settings/template \
  -H "Authorization: Bearer <access_token>"
```

Исходный код: `settings_app/router.py`, `settings_app/services.py`, `services/extraction_templates.py`

---

### PUT /settings/template

**Аутентификация:** Bearer JWT
**Описание:** Выбрать шаблон извлечения для текущего пользователя. Код:
`settings_app/router.py` (`write_template_settings`),
`settings_app/services.py::set_extraction_template`. Имя проверяется по
реестру `TEMPLATES` (`services/extraction_templates.py`); сохраняется в
`users.extraction_template`. Шаблон меняет обработку только новых сообщений —
уже созданные задачи сохраняют прежний `template_type`.

**Тело запроса** (`TemplateWrite`, `settings_app/schemas.py`):

```json
{
  "template": "crm_activity"
}
```

Допустимые значения: `task_finance`, `crm_activity`, `field_report`,
`shift_handover`. Скрытые `task` и `finance` отклоняются с 422 (для
совместимости они остаются в реестре и в старых задачах).

**Ответ 200** (`MaxBotSettingsSaved`):

```json
{
  "ok": true
}
```

**Ошибки:**

| Код | Когда | Тело |
|---|---|---|
| 401 | Нет/битый JWT | `{"detail": "Could not validate credentials"}` |
| 422 | Неизвестный/скрытый шаблон или пустое поле | `{"detail": "Unknown template: ..."}` / `{"detail": "Template is not available: ..."}` / `{"detail": [...]}` |

**Пример curl:**

```bash
curl -X PUT http://localhost:8000/settings/template \
  -H "Authorization: Bearer <access_token>" \
  -H "Content-Type: application/json" \
  -d '{"template": "crm_activity"}'
```

Исходный код: `settings_app/router.py`, `settings_app/services.py`, `services/extraction_templates.py`

---

### GET /settings/prompts

**Аутентификация:** Bearer JWT
**Описание:** Промпты и лимиты длины ответа для «Дать пинка» (`/tasks/stimul`)
и «Дать совет» (`/tasks/advice`). Код: `settings_app/router.py`
(`read_prompt_settings`), `settings_app/services.py::get_prompt_settings`.

**Ответ 200** (`PromptsRead`, `settings_app/schemas.py`):

```json
{
  "stimul_prompt": "Ты — старый британский дворецкий...",
  "advice_prompt": "Ты — личный коуч-тренер...",
  "stimul_default_prompt": "Ты — старый британский дворецкий...",
  "advice_default_prompt": "Ты — личный коуч-тренер...",
  "stimul_max_chars": 1200,
  "advice_max_chars": 2000
}
```

Если пользователь не менял промпт, возвращается дефолтный текст (и он же в
`*_default_prompt`). Лимиты по умолчанию: 1200 и 2000 символов.

**Ошибки:** 401 — нет/битый токен.

---

### PUT /settings/prompts

**Аутентификация:** Bearer JWT
**Описание:** Сохранить пользовательские промпты и лимиты длины. Код:
`settings_app/router.py` (`write_prompt_settings`),
`settings_app/services.py::set_prompt_settings`.

**Тело запроса** (`PromptsWrite`): все четыре поля обязательны —
`stimul_prompt`, `advice_prompt` (1..10000 символов) и `stimul_max_chars`,
`advice_max_chars` (100..10000). Промпт подставляется как system-сообщение
LLM, лимит добавляется в user-сообщение («ответ не длиннее N символов») и
дополнительно обрезается по границе слова с «…».

```json
{
  "stimul_prompt": "Ты — строгий наставник...",
  "advice_prompt": "Ты — коуч...",
  "stimul_max_chars": 800,
  "advice_max_chars": 1500
}
```

**Ответ 200** (`MaxBotSettingsSaved`): `{"ok": true}`.

**Ошибки:** 401 — нет/битый токен; 422 — пустой промпт или лимит вне
диапазона.

Исходный код: `settings_app/router.py`, `settings_app/services.py`,
`services/motivation.py`

## Связанные документы

- [README.md](README.md) — обзор API
- [webhooks.md](webhooks.md) — куда MAX присылает события после регистрации
- [../guides/how-max-bot-works.md](../guides/how-max-bot-works.md) — `getMe`, `set_webhook`, секрет
- [../adr/0005-multitenancy-one-bot-per-user.md](../adr/0005-multitenancy-one-bot-per-user.md) — один бот на пользователя
- [../adr/0007-fernet-encryption.md](../adr/0007-fernet-encryption.md) — шифрование токенов
- [../operations/security.md](../operations/security.md) — секреты и ротация
- [../guides/how-extraction-templates-work.md](../guides/how-extraction-templates-work.md) — как работают шаблоны извлечения
- [../adr/0016-extraction-templates.md](../adr/0016-extraction-templates.md) — решение по шаблонам
