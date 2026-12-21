# Webhooks API

## TL;DR

Два webhook-эндпоинта:

- `POST /webhooks/max` — общий MAX-бот портала (`MAX_BOT_TOKEN` /
  `MAX_WEBHOOK_SECRET`): регистрация/удаление аккаунта в чате, меню команд,
  callback-кнопки и приём сообщений;
- `POST /webhooks/max/{user_id}` — режим «свой бот у пользователя»
  (`max_bots`, секрет из БД).

Оба защищены заголовком `X-Max-Bot-Api-Secret` (сравнение через
`hmac.compare_digest`). Принимает голос (`audio`/`voice`),
изображения (`image`/`photo`), документы (`document`/`file`) и текст
(`message.body.text`). Сообщение сохраняется в `voice_messages` с
`message_type` (`voice` | `text` | `image` | `document`), идемпотентно по
`max_message_id`, и ставится в очередь ARQ; ответ — `{"ok": true}`. Если
очередь недоступна, возвращается `503`, чтобы MAX повторил доставку.
Подробнее — в [guides/how-media-and-finance-work.md](../guides/how-media-and-finance-work.md).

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

### POST /webhooks/max (общий бот портала)

**Аутентификация:** `X-Max-Bot-Api-Secret` (сравнивается с
`MAX_WEBHOOK_SECRET` из `.env`).
**Описание:** Webhook общего MAX-бота «Слово в дело». Если
`MAX_BOT_TOKEN`/`MAX_WEBHOOK_SECRET` не заданы — **404**
`Global MAX bot is not configured`; без заголовка или с неверным секретом —
**403**. Код: `max_integration/bot.py::global_max_webhook`.

Webhook регистрируется при старте приложения (`setup_global_bot`,
`PATCH /me/commands` + `POST /subscriptions`) на
`{MAX_WEBHOOK_BASE_URL}/webhooks/max` с событиями `message_created`,
`bot_started`, `message_callback`.

Обрабатываемые события:

| `update_type` | Что делает бот |
|---|---|
| `bot_started` | Создаёт аккаунт портала по `user.user_id` (или находит существующий), присылает логин, пароль (только при создании) и кнопку-ссылку «Открыть портал». |
| `message_created` | Команды `/start`, `/portal`, `/tasks`, `/about`, `/reset_password`, `/delete`, `/stimul`, `/advice`, `/help`. `/tasks` присылает актуальные открытые задачи от старых к новым (`DD.MM.YYYY HH:MM — Заголовок: описание`), `/about` — рассказ о возможностях (до проверки регистрации). Текст/голос/фото/документ от зарегистрированного пользователя — дальше в общую обработку (`handle_message_created`: `voice_messages` → ARQ `process_voice`). От незарегистрированного — ответ «Сначала напишите /start». В групповых чатах игнорируется. |
| `message_callback` | Inline-кнопки: `delete` (спросить подтверждение), `delete_confirm` (удалить аккаунт и данные), `delete_cancel`, `tasks`, `about`, `portal`, `reset_password`, `stimul`, `advice`, `help`. На нажатие отвечает `POST /answers` (`callback_id`). Кнопка «Задачи» заменила «Аккаунт», добавлена «О проекте». |

Аккаунт привязан к MAX `user_id` (`users.max_user_id`, UNIQUE): один
MAX-пользователь — один аккаунт портала. Логин генерируется как
`max<user_id>` (с суффиксом при занятости), пароль — случайный 12 символов
(хранится bcrypt-хеш). Удаление аккаунта (`/delete` → «Да, удалить»)
каскадно удаляет `tasks`, `voice_messages` и `max_bots` пользователя.

**Пример curl:**

```bash
curl -X POST http://localhost:8000/webhooks/max \
  -H "Content-Type: application/json" \
  -H "X-Max-Bot-Api-Secret: <MAX_WEBHOOK_SECRET>" \
  -d '{"update_type": "bot_started", "chat_id": 4242, "user": {"user_id": 4242}}'
```

Исходный код: `max_integration/bot.py`, `max_integration/accounts.py`

---

### POST /webhooks/max/{user_id}

**Аутентификация:** `X-Max-Bot-Api-Secret`
**Описание:** Принять update от MAX. Код: `max_integration/webhook.py:67–216`.

**Path-параметр:** `user_id` — id пользователя портала (владельца бота);
именно этот `user_id` подставляется в URL при `PUT /settings/max`
(`settings_app/services.py:32`).

**Формат update от MAX** (поля, которые читает код):

Голосовое:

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

Текст:

```json
{
  "update_type": "message_created",
  "message": {
    "sender": {"user_id": 111},
    "recipient": {"chat_id": 222},
    "body": {
      "mid": "mid-text-1",
      "text": "Купил цемент 3500 рублей, Леруа, наличные"
    }
  }
}
```

Изображение (чек):

```json
{
  "update_type": "message_created",
  "message": {
    "sender": {"user_id": 111},
    "recipient": {"chat_id": 222},
    "body": {
      "mid": "mid-img-1",
      "attachments": [
        {
          "type": "image",
          "payload": {"token": "<image token>", "url": "https://..."}
        }
      ]
    }
  }
}
```

Документ:

```json
{
  "update_type": "message_created",
  "message": {
    "sender": {"user_id": 111},
    "recipient": {"chat_id": 222},
    "body": {
      "mid": "mid-doc-1",
      "attachments": [
        {
          "type": "document",
          "payload": {
            "token": "<file token>",
            "url": "https://...",
            "filename": "check.pdf"
          }
        }
      ]
    }
  }
}
```

Что использует код:
- `update_type` — обрабатывается только `message_created`; остальные типы
  игнорируются с `200 {"ok": true}` (`stage=ignored reason=update_type`);
- `message.body.mid` → `max_message_id`; отсутствие → **400**
  `Invalid update: missing message mid`;
- `message.body.attachments[]` — `_extract_media` ищет поддерживаемое
  вложение с приоритетом **`audio`/`voice` > `image`/`photo` >
  `document`/`file`**. Если вложений нет — обрабатывается
  `message.body.text` (текст уступает вложению);
- **голос** (`audio`/`voice`) → `message_type="voice"`;
- **изображение** (`image`, алиас `photo`) → `message_type="image"`,
  `file_id = payload.token or payload.url`, `file_url = payload.url`, лимит 10 MB
  (`MAX_FILE_SIZE_BYTES`);
- **документ** (`document`, алиас `file`) → `message_type="document"`,
  `file_id = payload.token or payload.url`, `file_url = payload.url`;
  `original_filename` — первое непустое из `attachment.filename` (актуальный
  MAX `FileAttachment`), затем `payload.filename` / `name` / `title`
  (fallback), иначе `null`; лимит 20 MB
  (`MAX_DOCUMENT_SIZE_BYTES`); расширения
  `pdf, docx, txt, csv, xlsx, xls` (`SUPPORTED_DOCUMENT_EXTENSIONS`);
  известное неподдерживаемое расширение (`.exe`, `.zip`) → `200 ignored`
  (`reason=unsupported_document`); `.xls` webhook принимает, а воркер
  отклоняет с `MSG_XLS_UNSUPPORTED` («XLS не поддерживается, пришлите файл в
  формате XLSX») — см. [ADR-0019](../adr/0019-document-parsing.md);
- **текст** (`body.text`) — только при отсутствии вложений:
  `message_type="text"`, `text_content = str(body.text)`, `file_id = null`.
  `body.text` отсутствует (`null`) → `200 ignored`
  (`reason=no_supported_media`); пустая/пробельная строка → **400**
  `Invalid update: empty text`; длина `> 4096` (`MAX_TEXT_LENGTH`) → **400**
  `Invalid update: text too long`;
- `attachment.size` (актуальный MAX `FileAttachment`) или
  `attachment.payload.size` (fallback) — если передан и превышает лимит
  (10 MB для voice/image, 20 MB для document), событие игнорируется с
  `200 {"ok": true}` (`reason=file_too_large`); если размера нет — лимит
  проверяет воркер при скачивании;
- отсутствие `token`/`url` у выбранного вложения → **400**
  `Invalid update: missing attachment file id`;
- `message.recipient.chat_id`, иначе `message.sender.user_id` → `voice_messages.chat_id`
  (куда отвечать в MAX);
- в `worker.py` при скачивании `get_file(bot_token, file_url or file_id)`
  скачивает медиа по `payload.url` без заголовка `Authorization` (подписанная
  ссылка MAX; отдельного `GET /files/{fileId}` в API нет). Если `file_url`
  пуст — fallback на старый путь `/files/{file_id}` с токеном.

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

Возвращается также для игнорируемых событий: не `message_created`
(`reason=update_type`), нет ни вложения, ни текста (`reason=no_supported_media`),
неподдерживаемое расширение документа (`reason=unsupported_document`), файл
слишком большой (`reason=file_too_large`), дубликат уже обработанной задачи
(`reason=duplicate`). Причина пишется в лог (`stage=ignored reason=...`), в
теле ответа остаётся только `{"ok": true}`.

**Ошибки:**

| Код | Когда | Тело |
|---|---|---|
| 400 | Невалидный JSON / не объект | `{"detail": "Invalid JSON"}` |
| 400 | Нет `message.body.mid` | `{"detail": "Invalid update: missing message mid"}` |
| 400 | Нет `token`/`url` у вложения | `{"detail": "Invalid update: missing attachment file id"}` |
| 400 | Пустой/пробельный текст | `{"detail": "Invalid update: empty text"}` |
| 400 | Текст длиннее 4096 символов | `{"detail": "Invalid update: text too long"}` |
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

Дальнейшую обработку делает ARQ-воркер `worker.py::process_voice`:
ветвление по `message_type` (text → `text_content`; image → скачивание →
vision; document → `.xls` → отказ, иначе скачивание → document_provider;
voice → скачивание → STT) → `transcript` → LLM → `INSERT tasks` → ответ в
MAX → статус в Redis → `PUBLISH ws:events`. Подробно — в
[guides/how-max-bot-works.md](../guides/how-max-bot-works.md),
[guides/how-arq-works.md](../guides/how-arq-works.md) и
[guides/how-media-and-finance-work.md](../guides/how-media-and-finance-work.md).

## Связанные документы

- [README.md](README.md) — обзор API
- [settings.md](settings.md) — регистрация webhook через `PUT /settings/max`
- [../guides/how-max-bot-works.md](../guides/how-max-bot-works.md)
- [../guides/how-idempotency-works.md](../guides/how-idempotency-works.md)
- [../guides/how-media-and-finance-work.md](../guides/how-media-and-finance-work.md)
- [../adr/0008-idempotency-voice-message-id.md](../adr/0008-idempotency-voice-message-id.md)
- [../adr/0013-503-on-arq-pool-none.md](../adr/0013-503-on-arq-pool-none.md)
- [../adr/0017-multi-media-input.md](../adr/0017-multi-media-input.md)
- [../adr/0019-document-parsing.md](../adr/0019-document-parsing.md)
- [../operations/troubleshooting.md](../operations/troubleshooting.md)
