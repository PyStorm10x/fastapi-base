# Webhooks API

## TL;DR

`POST /webhooks/max/{user_id}` — публичный эндпоинт, на который MAX
присылает события сообщений. Защищён заголовком `X-Max-Bot-Api-Secret`
(сравнение через `hmac.compare_digest`). Голосовое вложение сохраняется в
`voice_messages` (идемпотентно по `max_message_id`) и ставится в очередь ARQ;
ответ — `{"ok": true}`. Если очередь недоступна, возвращается `503`, чтобы
MAX повторил доставку.

## Аутентификация

Не Bearer JWT, а секрет webhook:

- заголовок `X-Max-Bot-Api-Secret: <webhook_secret>`;
- ожидаемое значение хранится в `max_bots.webhook_secret_encrypted` и
  расшифровывается при проверке (`max_integration/webhook.py:46–55`).

Порядок проверок в `verify_max_secret` (`max_integration/webhook.py:25–56`):

1. нет `max_bots` для `user_id` → **404** `Bot not found`;
2. бот неактивен (`is_active=False`) → **403** `Bot is inactive`;
3. заголовок отсутствует → **403** `Missing secret`;
4. ошибка расшифровки секрета или несовпадение → **403** `Invalid secret`.

## Эндпоинт

### POST /webhooks/max/{user_id}

**Аутентификация:** `X-Max-Bot-Api-Secret`
**Описание:** Принять update от MAX. Код: `max_integration/webhook.py:67–216`.

**Path-параметр:** `user_id` — id пользователя портала (владельца бота);
именно этот `user_id` подставляется в URL при `PUT /settings/max`
(`settings_app/services.py:32`).

**Формат update от MAX** (поля, которые читает код):

```json
{
  "update_type": "message_created",
  "message": {
    "sender": {"user_id": 111},
    "recipient": {"chat_id": 222},
    "body": {
      "mid": "mid-123",
      "attachments": [
        {
          "type": "audio",
          "payload": {
            "url": "https://...",
            "token": "<file token>",
            "size": 12345
          }
        }
      ]
    }
  }
}
```

Что использует код:
- `update_type` — обрабатывается только `message_created`; остальные типы
  игнорируются с `200 {"ok": true}` (`строки 94–98`);
- `message.body.mid` → `max_message_id`; отсутствие → **400**
  `Invalid update: missing message mid`;
- `message.body.attachments[]` — ищется вложение с `type` `audio` или `voice`
  (`_extract_audio`, строки 59–64); если нет — `200 {"ok": true}` (сообщение
  не голосовое);
- `attachment.payload.size` — если передан и `> 10 МБ` (`MAX_FILE_SIZE_BYTES`,
  строка 20), событие игнорируется с `200 {"ok": true}`; в MAX API в
  `payload` обычно только `{url, token}`, тогда размер проверяет воркер при
  скачивании (`worker.py:121–129`);
- `attachment.payload.token` (или `url`, если `token` нет) → `voice_messages.file_id`;
  отсутствие → **400** `Invalid update: missing audio file id`;
- `message.recipient.chat_id`, иначе `message.sender.user_id` → `voice_messages.chat_id`
  (куда отвечать в MAX);
- в `worker.py` при скачивании `get_file(bot_token, file_id)` передаёт
  `file_id` в путь `/files/{file_id}` (`max_integration/client.py:87–93`) —
  для MAX это `token` вложения.

**Идемпотентность при дубликате** (`строки 146–186`):

1. Ищется `voice_messages` по `max_message_id`. Если нет — INSERT;
   при `IntegrityError` (гонка/дубликат) — `rollback()` и повторный SELECT.
   Если запись есть, но `chat_id` был пуст — дозаполняется.
2. Проверяется, есть ли уже задача с этим `voice_message_id`
   (`tasks_repository.get_by_voice_message_id`). Если есть — логируется
   `stage=ignored reason=duplicate` и возвращается `200 {"ok": true}` **без
   постановки в очередь**.
3. Иначе — `enqueue_job("process_voice", voice_message.id, request_id)`.
   После этого best-effort пишется статус в Redis:
   `voice:{max_message_id} = {"status": "processing", "task_id": null}`
   (TTL 1 час).

**Ответ 200:**

```json
{"ok": true}
```

Возвращается также для игнорируемых событий (не `message_created`, без
аудио, файл слишком большой, дубликат уже обработанной задачи).

**Ошибки:**

| Код | Когда | Тело |
|---|---|---|
| 400 | Невалидный JSON / не объект | `{"detail": "Invalid JSON"}` |
| 400 | Нет `message.body.mid` | `{"detail": "Invalid update: missing message mid"}` |
| 400 | Нет `token`/`url` у аудио-вложения | `{"detail": "Invalid update: missing audio file id"}` |
| 403 | Бот неактивен | `{"detail": "Bot is inactive"}` |
| 403 | Нет заголовка `X-Max-Bot-Api-Secret` | `{"detail": "Missing secret"}` |
| 403 | Неверный секрет / ошибка расшифровки | `{"detail": "Invalid secret"}` |
| 404 | Нет `max_bots` для `user_id` | `{"detail": "Bot not found"}` |
| 422 | `user_id` не число | `{"detail": [...]}` |
| 503 | `app.state.arq_pool is None` (Redis недоступен) | `{"detail": "Queue unavailable"}` |

Проверка `arq_pool` выполняется **после** записи `voice_messages` и проверки
дубликата: при повторной доставке после восстановления Redis запись не
создаётся заново (см. [ADR-0013](../adr/0013-503-on-arq-pool-none.md)).

**Пример curl:**

```bash
curl -X POST http://localhost:8000/webhooks/max/1 \
  -H "Content-Type: application/json" \
  -H "X-Max-Bot-Api-Secret: <webhook_secret>" \
  -d '{
    "update_type": "message_created",
    "message": {
      "sender": {"user_id": 111},
      "recipient": {"chat_id": 222},
      "body": {
        "mid": "mid-123",
        "attachments": [
          {"type": "audio", "payload": {"token": "file-token-1"}}
        ]
      }
    }
  }'
```

Исходный код: `max_integration/webhook.py`, `max_integration/models.py`, `services/voice_status.py`, `settings_app/services.py`

## Что происходит после 200

Дальнейшую обработку делает ARQ-воркер: `worker.py::process_voice` →
скачивание аудио → STT → LLM → `INSERT tasks` → ответ в MAX → статус в Redis
→ `PUBLISH ws:events`. Подробно — в
[guides/how-max-bot-works.md](../guides/how-max-bot-works.md) и
[guides/how-arq-works.md](../guides/how-arq-works.md).

## Связанные документы

- [README.md](README.md) — обзор API
- [settings.md](settings.md) — регистрация webhook через `PUT /settings/max`
- [../guides/how-max-bot-works.md](../guides/how-max-bot-works.md)
- [../guides/how-idempotency-works.md](../guides/how-idempotency-works.md)
- [../adr/0008-idempotency-voice-message-id.md](../adr/0008-idempotency-voice-message-id.md)
- [../adr/0013-503-on-arq-pool-none.md](../adr/0013-503-on-arq-pool-none.md)
- [../operations/troubleshooting.md](../operations/troubleshooting.md)
