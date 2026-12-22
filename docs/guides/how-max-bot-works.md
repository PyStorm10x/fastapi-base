# Как работает интеграция с MAX-ботом

## TL;DR

Есть два режима:

- **Общий бот портала** (`MAX_BOT_TOKEN` + `MAX_WEBHOOK_SECRET` в `.env`) —
  один бот на всё приложение. При старте приложение регистрирует webhook
  `POST /webhooks/max` (события `message_created`, `bot_started`,
  `message_callback`) и меню команд `PATCH /me/commands`. Пользователь
  пишет `/start` — создаётся аккаунт портала, привязанный к MAX `user_id`;
  бот присылает логин, пароль и кнопку-ссылку на `/portal/enter`, которая
  сразу входит в аккаунт (и открывает вкладку «Задачи»). `/delete` удаляет
  аккаунт и все данные,   `/stimul` («Дать пинка») присылает художественный
  разбор задач и финансов от дворецкого (LLM + fallback), `/advice`
  («Дать совет») — разбор планов и финансов от коуча (LLM + fallback).
- **Свой бот у пользователя** — пользователь портала вводит `bot_token` и
  `webhook_secret` своего бота; бэкенд проверяет токен через `getMe`,
  регистрирует webhook у MAX (`POST /subscriptions`) и сохраняет секреты
  зашифрованными (Fernet).

В обоих режимах MAX присылает события с заголовком `X-Max-Bot-Api-Secret`;
бэкенд проверяет секрет, вынимает вложение/текст из update, сохраняет
`voice_messages` и ставит задачу в ARQ. Ответы в MAX отправляются через
`POST /messages` с заголовком `Authorization: <bot_token>`.

## Общий бот портала (`max_integration/bot.py`)

Код: `max_integration/bot.py` (webhook, команды, меню, callback-кнопки),
`max_integration/accounts.py` (аккаунты), `auth.py` (ссылка-вход),
`templates/portal_enter.html`.

### Жизненный цикл аккаунта

1. `bot_started` (нажатие «Начать» / deep-link) или `/start` →
   `accounts.ensure_account(session, max_user_id, chat_id, display_name)`:
   - `display_name` берётся из профиля MAX (`accounts.display_name_from_max`:
     `first_name` + `last_name`, fallback `name`/`username`, обрезка до 255);
   - если `users.max_user_id` уже есть — возвращается существующий аккаунт
     (пароль не показывается повторно), при необходимости обновляются
     `max_chat_id` и `display_name` (`touch_chat_id`);
   - иначе создаётся `User(email="max<user_id>", hashed_password=bcrypt(...),
     max_user_id=..., max_chat_id=..., display_name=...)`, пароль — 12
     случайных символов без похожих (`l/I/1`, `o/O/0`). Гонка двух `/start`
     ловится через `IntegrityError` → повторный SELECT.
2. Бот отвечает текстом с логином и паролем (пароль — только при создании)
   и inline-кнопкой `{"type": "link", "text": "Открыть портал", "url":
   "https://<домен>/portal/enter?token=..."}`.
3. Ссылка — JWT HS256 с `purpose="portal_link"`, `sub=user_id`, TTL
   `PORTAL_LINK_EXPIRE_MINUTES` (7 дней). `get_current_user` отклоняет JWT с
    `purpose`, поэтому ссылка не работает как Bearer для API: страница
    `/portal/enter` отправляет токен на `POST /auth/portal-link`, получает
    обычный `access_token` и переходит на `/portal`. Обмен идемпотентен и
    защищён мягким лимитом `PORTAL_LINK_RULE` (60/мин на IP клиента из
    `X-Real-Ip`/`X-Forwarded-For`), поэтому повторное открытие ссылки не
    вызывает «Ссылка устарела».
4. Команды: `/start`, `/portal`, `/tasks`, `/about`, `/reset_password`,
   `/delete`, `/stimul`, `/advice`, `/help`. `/tasks` (и callback `tasks`)
   вызывает `_send_tasks`: `list_open_tasks_for_bot` выбирает открытые задачи
   (кроме `template_type="finance"`) и сортирует от старых к новым
   (`due_at IS NULL`, `due_at ASC`, `created_at ASC`); `_format_tasks_text`
   выводит `• DD.MM.YYYY HH:MM — Заголовок: описание` (без срока —
   `без срока — Заголовок`). `/about` (и callback `about`) присылает
   `ABOUT_TEXT` о возможностях и доступна до проверки регистрации.
   `/reset_password` генерирует новый пароль (старый bcrypt-хеш
   перезаписывается), `/delete` спрашивает подтверждение inline-кнопками
   `delete_confirm` / `delete_cancel`. `/stimul` (и callback `stimul`)
   вызывает `_send_stimul` (`generate_stimul` — LLM-промпт дворецкого +
   fallback), `/advice` (callback `advice`) — `_send_advice`
   (`generate_advice` — промпт коуча + fallback); оба отправляют текст без
   кнопок. Промпты и лимиты символов берутся из `users` (настраиваются через
   `GET/PUT /settings/prompts`).
   Полное меню `main_menu()` — «Открыть портал», «Задачи», «Сбросить
   пароль», «Удалить аккаунт», «Дать пинка», «Дать совет», «О проекте»,
   «Помощь» — прикрепляется только к ответу на `/start` / `bot_started`: в
   MAX нет постоянной reply-клавиатуры, inline-кнопки живут только под
   сообщением, поэтому остальные ответы бота (включая ответы воркера) идут
   без кнопок, чтобы чат не превращался в ленту меню. Кнопка «Задачи»
   заменила «Аккаунт» (напоминание логина осталось в `/start`/`/portal`).
   У `/portal` — одна кнопка-ссылка «Открыть портал». Меню команд «/»
   обновляется через `PATCH /me/commands` (`BOT_COMMANDS` включает `tasks`,
   `about`, `stimul`, `advice`).
 5. Подтверждение удаления (`delete_confirm`) → `accounts.delete_account`:
    удаляются `kanban_cards`, `tasks`, `voice_messages`, `max_bots` и сам
    `User` (порядок важен из-за FK `tasks.voice_message_id →
    voice_messages.id`).

### Webhook и защита

- `POST /webhooks/max` — `verify_global_secret`: если `MAX_BOT_TOKEN` или
  `MAX_WEBHOOK_SECRET` пусты → **404**; нет/неверный заголовок
  `X-Max-Bot-Api-Secret` → **403** (`hmac.compare_digest`).
- В групповых чатах (`recipient.chat_type != "dialog"`) события игнорируются:
  личные данные видны только в личном диалоге с ботом.
- Сообщения не-команд от зарегистрированного пользователя передаются в
  `webhook.handle_message_created(request, session, user.id, payload)` — тот
  же разбор вложений/текста, идемпотентность и `enqueue_job("process_voice")`,
  что и в режиме своего бота. От незарегистрированного — ответ «Сначала
  напишите /start».
- `message_callback`: на нажатие отвечает `POST /answers?callback_id=...`
  (`notification="Готово"`), затем выполняет действие (`delete`,
  `delete_confirm`, `delete_cancel`, `tasks`, `about`, `account`, `portal`,
  `reset_password`, `stimul`, `advice`, `help`; `account` оставлен в
  обработчике для старых кнопок, но в меню его заменила `tasks`).
- Ошибки отправки в MAX логируются (`stage=send_error`) и не роняют webhook,
  чтобы MAX не ретраил и не дублировал события.

### Воркер

`worker.py::_resolve_bot_token`: если задан `MAX_BOT_TOKEN` и у пользователя
есть `max_user_id` — возвращается общий токен; иначе — личный бот из
`max_bots` (расшифровка Fernet). Так ответы на голосовые/фото/документы
уходят от того бота, через которого пришло сообщение.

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

`settings_app/services.py::save_bot_settings` выполняет шаги строго по
порядку:

1. `max_client.get_me(bot_token)` — `GET {MAX_API_BASE_URL}/me` с заголовком
   `Authorization: <bot_token>`. Базовый URL —
   `https://platform-api2.max.ru` (старые `botapi.max.ru` и
   `platform-api.max.ru` не работают). Если MAX вернул 401/403 —
   `MaxAuthError` → API отвечает **400** `Bot token rejected by MAX`.
   Из ответа берётся `user_id` → `max_bot_id`.
2. `max_client.set_webhook(bot_token, url, secret)` —
   `POST {MAX_API_BASE_URL}/subscriptions` с JSON
   `{"url": ..., "update_types": ["message_created"], "secret": ...}`.
   URL строится как `{MAX_WEBHOOK_BASE_URL}/webhooks/max/{user_id}`.
   Ответ MAX может быть `200 {"success": false, ...}` — клиент проверяет
   поле `success` и поднимает `MaxAPIError`.
3. Только после успеха — запись в `max_bots`: `bot_token_encrypted`,
   `webhook_secret_encrypted` (через `services/crypto.py::encrypt`),
   `max_bot_id`, `is_active=True`. Повторный `PUT` обновляет существующую
   строку (уникальность `max_bots.user_id`).

Токен и `webhook_secret` в `.env` не задаются: каждый пользователь вводит
их через `PUT /settings/max`. Токен берётся на
`https://business.max.ru/self` → «Чат-боты» → «⋮» → «Настройки» (нужен
верифицированный профиль ИП/юрлица/самозанятого — резидента РФ);
`webhook_secret` — 5–256 символов `[A-Za-z0-9_-]`.

TLS: `platform-api2.max.ru` подписан НУЦ Минцифры, которого нет в certifi,
поэтому `services/tls.py::build_ssl_context` добавляет
`certs/russian_trusted_root_ca.pem` (путь — `MAX_CA_BUNDLE`) к публичным CA.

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
| `attachment.payload.url` | `voice_messages.file_url` — подписанная ссылка для скачивания |
| `attachment.size` / `payload.size` | если передан и > лимита (10 МБ voice/image, 20 МБ document) — игнор с 200; fallback на `payload.size` |
| `attachment.filename` / `payload.filename` | `original_filename` для документов (в актуальном MAX — на уровне вложения) |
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

- `get_file(bot_token, file_url or file_id)` → скачивает медиа по
  `payload.url` (подписанная ссылка MAX) **без** заголовка `Authorization`,
  чтобы токен не утекал на CDN. Если URL нет — fallback на
  `GET {base}/files/{file_id}` с `Authorization: <bot_token>`.
- `send_message(bot_token, chat_id, text)` → `POST {base}/messages` с
  `Authorization: <bot_token>`; если `chat_id` числовой — добавляется
  query-параметр `user_id`.
- Ошибки клиента: `MaxAuthError` (401/403), `MaxAPIUnavailable` (сеть,
  таймаут, 5xx), `MaxAPIError` (прочие 4xx и `success: false`).

Заголовок авторизации — `Authorization: <bot_token>`; query-параметр
`access_token` больше не используется (комментарий в `client.py:47–48`,
тест `test_max_client_uses_authorization_header` в `tests/test_stt_llm.py:246`).

### Шаг 4: ответы пользователю в MAX

В воркере (`worker.py::_build_reply`):
- успех: `Задача создана: {title}, срок: {дата или "не указан"}`, где дата
  форматируется человекочитаемо: `11.12.2026 в 00:00`
  (`_format_due`, `%d.%m.%Y в %H:%M`); для CRM-активности с
  `next_action_date` добавляется `, срок: {дата}`;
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

- **Ловушка 1:** передать токен в query-параметре `access_token` или
  использовать старый домен `botapi.max.ru`.
  - Почему: старые примеры MAX API использовали query-параметр и другой
    домен; актуальный API — `https://platform-api2.max.ru` и заголовок
    `Authorization: <token>`.
  - Как избежать: `MaxClient._auth_headers` и `config.max_api_base_url`;
    тесты `test_max_client_uses_authorization_header`,
    `test_max_client_set_webhook_payload`.
- **Ловушка 1a:** `CERTIFICATE_VERIFY_FAILED` при запросе к MAX.
  - Почему: сертификат `platform-api2.max.ru` выпущен НУЦ Минцифры, его
    нет в стандартном certifi.
  - Как избежать: `MAX_CA_BUNDLE=certs/russian_trusted_root_ca.pem`
    (`services/tls.py::build_ssl_context`).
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
  `voice_messages` (Alembic-миграция) и заполнять в `webhook.py`. Пример уже
  реализован для имени пользователя: `users.display_name` заполняется в
  `max_integration/accounts.py` из `sender` / `callback.user` / `user`.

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
