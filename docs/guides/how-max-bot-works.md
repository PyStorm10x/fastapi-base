# Как работает интеграция с MAX-ботом

## TL;DR

Пользователь портала вводит `bot_token` и `webhook_secret` своего бота;
бэкенд проверяет токен через `getMe`, регистрирует webhook у MAX
(`POST /subscriptions`) и сохраняет секреты зашифрованными (Fernet). MAX
присылает события на `POST /webhooks/max/{user_id}` с заголовком
`X-Max-Bot-Api-Secret`; бэкенд проверяет секрет, вынимает аудио-вложение из
update, сохраняет `voice_messages` и ставит задачу в ARQ. Ответы в MAX
отправляются через `POST /messages` с заголовком `Authorization: <bot_token>`.

## Проблема

MAX не умеет сам «доставлять» голосовые в наш портал: он умеет только
вызывать HTTP webhook по публичному HTTPS-URL и ходить в Bot API по токену.
Нужно:
1. Связать конкретного бота с конкретным пользователем портала (иначе чей
   бот — непонятно).
2. Убедиться, что входящий запрос действительно от MAX (защита от подделки
   webhook).
3. Разобрать структуру update MAX и достать из него файл голосового.
4. Ответить пользователю в чат MAX.

## Как устроено

### Шаг 1: настройка бота (`PUT /settings/max`)

`settings_app/services.py::save_bot_settings` (строки 16–54) выполняет шаги
строго по порядку:

1. `max_client.get_me(bot_token)` — `GET {MAX_API_BASE_URL}/me` с заголовком
   `Authorization: <bot_token>` (`max_integration/client.py:45–55`). Если
   MAX вернул 401/403 — `MaxAuthError` → API отвечает **400**
   `Bot token rejected by MAX`. Из ответа берётся `id` → `max_bot_id`.
2. `max_client.set_webhook(bot_token, url, secret)` —
   `POST {MAX_API_BASE_URL}/subscriptions` с JSON `{"url": ..., "secret": ...}`
   (`max_integration/client.py:57–64`). URL строится как
   `{MAX_WEBHOOK_BASE_URL}/webhooks/max/{user_id}` (строка 32 сервиса).
3. Только после успеха — запись в `max_bots`: `bot_token_encrypted`,
   `webhook_secret_encrypted` (через `services/crypto.py::encrypt`),
   `max_bot_id`, `is_active=True`. Повторный `PUT` обновляет существующую
   строку (уникальность `max_bots.user_id`).

Важно: если `getMe` или `set_webhook` упали, в БД ничего не пишется.

### Шаг 2: входящий webhook (`POST /webhooks/max/{user_id}`)

```mermaid
sequenceDiagram
    participant M as MAX
    participant W as FastAPI webhook.py
    participant DB as PostgreSQL
    participant R as Redis / ARQ

    M->>W: POST /webhooks/max/{user_id}<br/>X-Max-Bot-Api-Secret: secret
    W->>DB: get_bot_settings(user_id)
    alt нет бота
        W-->>M: 404 Bot not found
    else бот неактивен
        W-->>M: 403 Bot is inactive
    else секрет не совпал
        W-->>M: 403 Missing/Invalid secret
    end
    W->>W: parse JSON, update_type == message_created?
    W->>W: attachments: type in ("audio","voice")?
    W->>DB: INSERT voice_messages (max_message_id UNIQUE)
    W->>DB: get_by_voice_message_id → уже есть задача?
    W->>R: enqueue_job("process_voice", voice.id, request_id)
    W->>R: SET voice:{mid} = processing (best-effort)
    W-->>M: 200 {"ok": true}
```

**Проверка секрета** — `max_integration/webhook.py::verify_max_secret`
(строки 25–56), FastAPI-зависимость (`Depends`):

- `get_bot_settings(session, user_id)` → нет бота → 404;
- `not bot.is_active` → 403;
- нет заголовка `X-Max-Bot-Api-Secret` → 403 `Missing secret`;
- `expected = decrypt(bot.webhook_secret_encrypted)`; если расшифровка упала
  → 403 `Invalid secret`;
- `hmac.compare_digest(x_max_bot_api_secret, expected)` — сравнение за
  постоянное время, чтобы нельзя было подобрать секрет по времени ответа.

**Формат update** (то, что читает код, строки 87–144):

| Поле | Использование |
|---|---|
| `update_type` | обрабатывается только `message_created`; остальное → 200 `{"ok": true}` |
| `message.body.mid` | `voice_messages.max_message_id`; нет → 400 |
| `message.body.attachments[]` | ищем `type` `"audio"` или `"voice"` (`_extract_audio`, строки 59–64) |
| `attachment.payload.token` / `.url` | `voice_messages.file_id` (в приоритете `token`); нет → 400 |
| `attachment.payload.size` | если передан и > 10 МБ — игнор с 200; в MAX API обычно `size` отсутствует |
| `message.recipient.chat_id` / `message.sender.user_id` | `voice_messages.chat_id` (куда отвечать) |

`MAX_FILE_SIZE_BYTES = 10 * 1024 * 1024` (`webhook.py:20`, `worker.py:30`).
Если `size` не пришёл в update, лимит проверяется в воркере уже после
скачивания файла (`worker.py:121–129`).

**Дубликаты** (строки 146–186):
- `voice_messages.max_message_id` — UNIQUE; вставка через
  `try/except IntegrityError` с `rollback()` и повторным SELECT (работает и
  на SQLite, и на PostgreSQL);
- затем проверка `tasks_repository.get_by_voice_message_id` — если задача
  уже создана, ставим `stage=ignored reason=duplicate` и выходим без
  `enqueue_job`. Пока задачи нет, повторная доставка **снова ставит задачу в
  очередь** — дедупликация окончательно происходит в воркере (см.
  [how-idempotency-works.md](how-idempotency-works.md)).

**Очередь недоступна**: `arq_pool is None` → `503 Queue unavailable`, чтобы
MAX повторил доставку (см. [ADR-0013](../adr/0013-503-on-arq-pool-none.md)).

### Шаг 3: вызовы MAX API из воркера

- `get_file(bot_token, file_id)` → `GET {base}/files/{file_id}` с
  `Authorization: <bot_token>` (`max_integration/client.py:87–93`);
  `file_id` — это `token` вложения MAX.
- `send_message(bot_token, chat_id, text)` → `POST {base}/messages` с
  `Authorization: <bot_token>`; если `chat_id` числовой — добавляется
  query-параметр `user_id` (`client.py:74–85`).
- Ошибки клиента: `MaxAuthError` (401/403), `MaxAPIUnavailable` (сеть,
  таймаут, 5xx), `MaxAPIError` (прочие 4xx) — `client.py:27–43`.

Заголовок авторизации — `Authorization: <bot_token>`; query-параметр
`access_token` больше не используется (комментарий в `client.py:47–48`,
тест `test_max_client_uses_authorization_header` в `tests/test_stt_llm.py:246`).

### Шаг 4: ответы пользователю в MAX

В воркере (`worker.py:44–53`, `200–206`):
- успех: `Задача создана: {title}, срок: {due_at или "не указан"}`;
- `title == NOT_RECOGNIZED_TITLE`: `MSG_NOT_RECOGNIZED` =
  «Не смог распознать задачу, попробуйте переформулировать»;
- ошибка скачивания/размера/STT/LLM: `MSG_RETRY` = «Не смог обработать
  голосовое, попробуйте ещё раз».

Ошибка отправки ответа не роняет обработку — пишется warning
(`_send_reply`, строки 50–53). Если `chat_id` пуст — warning `No chat_id for
reply` и ответ не отправляется.

## Где в коде

| Файл | Что делает |
|---|---|
| `max_integration/client.py` | `MaxClient`: `get_me`, `set_webhook`, `delete_webhook`, `send_message`, `get_file`; исключения `MaxAPIError`/`MaxAuthError`/`MaxAPIUnavailable` |
| `max_integration/webhook.py` | Роутер `/webhooks/max/{user_id}`, `verify_max_secret`, разбор update, идемпотентность, enqueue |
| `max_integration/models.py` | `VoiceMessage` (`max_message_id` UNIQUE, `file_id`, `chat_id`, `transcript`) |
| `settings_app/services.py` | `save_bot_settings`: `getMe` → `set_webhook` → шифрование и сохранение |
| `settings_app/router.py` | `GET/PUT /settings/max`, маппинг ошибок MAX в 400/502/503 |
| `worker.py` | `get_file`, `send_message`, ответы пользователю |
| `services/crypto.py` | `encrypt`/`decrypt` для `bot_token` и `webhook_secret` |

## Частые ловушки

- **Ловушка 1:** передать токен в query-параметре `access_token`.
  - Почему: старые примеры MAX API использовали query-параметр; актуальный
    API требует заголовок `Authorization`.
  - Как избежать: `MaxClient._auth_headers` (`client.py:46–49`); тест
    `test_max_client_uses_authorization_header`.
- **Ловушка 2:** ждать, что дубликат webhook не поставит задачу в очередь.
  - Почему: пока задача не создана, `get_by_voice_message_id` возвращает
    `None`, и повторная доставка снова делает `enqueue_job`.
  - Как избежать: не полагаться на это; защита от дублей — `tasks.voice_message_id`
    UNIQUE в воркере (см. [how-idempotency-works.md](how-idempotency-works.md)).
- **Ловушка 3:** искать `size` в `payload` аудио-вложения.
  - Почему: в MAX API вложение `audio` содержит `payload {url, token}`, без
    `size` (`webhook.py:119–121`).
  - Как избежать: лимит 10 МБ проверяется ещё раз в воркере после
    скачивания.
- **Ловушка 4:** не зарегистрировать `MAX_WEBHOOK_BASE_URL`.
  - Почему: URL webhook строится из `MAX_WEBHOOK_BASE_URL`
    (`settings_app/services.py:32`); при дефолтном `https://your-domain.example`
    MAX будет ходить не туда.
  - Как избежать: задать реальный HTTPS-домен в `deploy/.env`.
- **Ловушка 5:** оставить `is_active=False` после смены бота.
  - Почему: `verify_max_secret` вернёт 403 `Bot is inactive`.
  - Как избежать: повторный `PUT /settings/max` ставит `is_active=True`.

## Как отладить

- `pytest tests/test_webhook.py -v` — все сценарии webhook (403/404/400/503,
  идемпотентность, лимит размера, игнор текста).
- `pytest tests/test_webhook.py -k duplicate_creates_single_voice_message` —
  дубликат не создаёт вторую `voice_messages`.
- `pytest tests/test_stt_llm.py -k max_client_uses_authorization_header` —
  заголовок авторизации MAX.
- `docker compose -f deploy/docker-compose.yml --env-file deploy/.env logs api | grep -E 'stage=(received|ignored|enqueued|error)'`
  — что происходит с webhook.
- `psql ... -c "SELECT id, max_message_id, chat_id FROM voice_messages ORDER BY id DESC LIMIT 5;"`
  — сохранённые голосовые.
- `curl -i -X POST http://localhost:8000/webhooks/max/1 -H "X-Max-Bot-Api-Secret: wrong" ...`
  — должен быть 403.

## Как расширить

- **Новый тип вложения** (например, кружок/video_note): добавить значение в
  `_extract_audio` (`max_integration/webhook.py:59–64`) и убедиться, что
  `file_id` извлекается из `payload.token`.
- **Обработка текстовых сообщений**: с [ADR-0017](../adr/0017-multi-media-input.md)
  текст принимается (`message_type="text"`, `text_content=message.body.text`);
  воркер передаёт `text_content` в LLM без STT. Исторически (до ADR-0017)
  текст игнорировался (`reason=no_voice`). См. [ADR-0017](../adr/0017-multi-media-input.md),
  [how-media-and-finance-work.md](how-media-and-finance-work.md).
- **Новое поле из MAX** (например, имя отправителя): добавить колонку в
  `voice_messages` (Alembic-миграция) и заполнять в `webhook.py`.

## Связанные документы

- [../api/webhooks.md](../api/webhooks.md) — контракт эндпоинта
- [../api/settings.md](../api/settings.md) — настройка бота
- [how-idempotency-works.md](how-idempotency-works.md)
- [how-arq-works.md](how-arq-works.md)
- [how-multitenancy-works.md](how-multitenancy-works.md)
- [../adr/0005-multitenancy-one-bot-per-user.md](../adr/0005-multitenancy-one-bot-per-user.md)
- [../adr/0007-fernet-encryption.md](../adr/0007-fernet-encryption.md)
- [../adr/0013-503-on-arq-pool-none.md](../adr/0013-503-on-arq-pool-none.md)
- Внешняя документация: MAX Bot API — `https://dev.max.ru/docs-api`
  (разделы «Подписки/webhook», «Сообщения», «Файлы»).
