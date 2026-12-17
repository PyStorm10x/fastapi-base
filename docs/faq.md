# Частые вопросы (FAQ)

## TL;DR

Ответы на вопросы двух аудиторий: пользователей портала (мастеров/менеджеров)
и разработчиков/деплойщиков. Каждый ответ — коротко, со ссылкой на документ,
где есть подробности.

## Я мастер / пользователь

### Почему бот не отвечает?

Проверьте по порядку: бот подключён и активен (`GET /settings/max` →
`"is_active": true`, `"has_token": true`), вы пишете именно **своему** боту
(каждому пользователю портала соответствует свой бот), сообщение —
голосовое (текстовые сообщения бот не обрабатывает). Если всё так, возможно,
временно недоступен один из внешних сервисов — попробуйте позже. Подробнее:
[guides/how-max-bot-works.md](guides/how-max-bot-works.md).

### Сколько это стоит?

Сам сервис — бесплатный open-source проект (лицензия MIT), вы платите только
за инфраструктуру: VPS, домен и, при необходимости, доступ к GigaChat/STT.
Детали тарифов внешних сервисов — на сайтах GigaChat и MAX.

### Куда деваются мои голосовые?

Голосовое сохраняется как запись в базе (`voice_messages`): идентификатор
сообщения MAX, идентификатор файла, чат и распознанный текст (транскрипт).
Само аудио после обработки не хранится — файл скачивается из MAX во время
обработки. Задачи, созданные из голосовых, хранятся в `tasks`. В логи
транскрипты и секреты не попадают. Подробнее:
[guides/how-idempotency-works.md](guides/how-idempotency-works.md),
[operations/security.md](operations/security.md).

### Можно ли подключить несколько ботов?

Нет: один пользователь портала = один MAX-бот (`max_bots.user_id` UNIQUE).
Повторное сохранение настроек обновляет того же бота. Это ограничение
продукта; подробнее — [adr/0005-multitenancy-one-bot-per-user.md](adr/0005-multitenancy-one-bot-per-user.md).

### Что если я удалил задачу?

Задача не удаляется физически, а получает статус `cancelled` (soft-delete) —
она остаётся в истории и доступна через `GET /tasks` или
`GET /tasks?status=cancelled`. Это нужно, чтобы повторная обработка того же
голосового не создала задачу заново. Подробнее:
[adr/0015-soft-delete-tasks.md](adr/0015-soft-delete-tasks.md).

### Безопасно ли хранить токен бота?

Да: `bot_token` и `webhook_secret` хранятся в базе в зашифрованном виде
(Fernet), а через API наружу не отдаются — только флаг `has_token`. Для
работы бота нужен ключ `FERNET_KEY`, который лежит в `.env` на сервере, а не
в базе. Подробнее: [adr/0007-fernet-encryption.md](adr/0007-fernet-encryption.md).

### Почему задача появилась не сразу?

Обработка голосового занимает несколько секунд: скачивание файла, распознавание
речи, запрос к языковой модели. Плюс список на странице «Мои задачи»
обновляется автоматически примерно раз в 5 секунд. Если через минуту задачи
нет — бот, скорее всего, ответил сообщением об ошибке в MAX. Подробнее:
[guides/how-arq-works.md](guides/how-arq-works.md).

### Почему бот ответил «Не смог распознать задачу»?

Языковая модель не смогла выделить из сказанного задачу. Переформулируйте
короче: одно действие + срок + ответственный («Позвонить Ивану завтра в
15:00»). Можно также добавить задачу вручную на странице «Мои задачи».
Подробнее: [user-guide.md](user-guide.md#что-делать-если-бот-ответил-не-смог-распознать-задачу).

### Как изменить или удалить задачу в портале?

В текущем интерфейсе кнопок для этого нет — список только для просмотра.
Изменить статус/название или удалить задачу можно через API
(`PATCH /tasks/{id}`, `DELETE /tasks/{id}`). Примеры curl — в
[user-guide.md](user-guide.md#редактирование-отметка-выполнено-удаление) и
[api/tasks.md](api/tasks.md).

### Работает ли бот с обычными (текстовыми) сообщениями?

Нет: webhook обрабатывает только сообщения с аудио-вложением (`audio` или
`voice`), текстовые сообщения игнорируются (`stage=ignored reason=no_voice`).
Текстовую задачу можно создать вручную на странице «Мои задачи».

## Я разработчик / хочу задеплоить

### Почему ARQ, а не Celery?

ARQ — асинхронная очередь на Redis, в котором проект уже нуждается (Pub/Sub
для WebSocket и статусы). Celery — синхронные воркеры и лишняя
инфраструктура для одной задачи `process_voice`. Подробнее:
[adr/0003-arq-vs-celery.md](adr/0003-arq-vs-celery.md).

### Почему старт приложения занимает ~11 секунд?

В dev без запущенного Redis `create_pool` ретраит подключение, после чего
приложение поднимается с `app.state.arq_pool = None`, а webhook отвечает 503,
пока Redis не появится. С Redis старт быстрый. Подробнее:
[adr/0013-503-on-arq-pool-none.md](adr/0013-503-on-arq-pool-none.md),
[development/setup.md](development/setup.md).

### Как добавить нового STT-провайдера?

Унаследовать `STTProvider` в `services/stt.py`, реализовать
`async def transcribe(file_bytes, mime) -> str`, добавить ветку в
`get_stt_provider` (при необходимости — новую переменную в `config.py` и
`.env.example`). Подробнее: [guides/how-stt-works.md](guides/how-stt-works.md).

### Как тестировать webhook?

В `tests/test_webhook.py` есть фабрики `_voice_update`, `_text_update`,
`_headers` и фикстуры `bot_user`/`pool`; `FakePool` подставляется в
`app.state.arq_pool`, секрет передаётся заголовком `X-Max-Bot-Api-Secret`.
Подробнее: [development/testing.md](development/testing.md).

### Что делать, если SaluteSpeech отключат?

Ничего: при `STT_PROVIDER=salutespeech` используется `FallbackProvider`
(primary SaluteSpeech → secondary GigaAM), а при `STT_PROVIDER=gigaam` —
основной GigaAM (SaluteSpeech подключается вторым, если задан
`SALUTE_API_KEY`). Если недоступны оба — `STTUnavailable`, бот ответит
«Не смог обработать голосовое». Подробнее:
[guides/how-stt-works.md](guides/how-stt-works.md).

### Как запустить проект локально?

См. [development/setup.md](development/setup.md): venv, `.env`, Redis,
`alembic upgrade head`, `uvicorn main:app --reload` и во втором терминале
`arq worker.WorkerSettings`. Быстрый старт — в [README.md](../README.md).

### Почему тесты зелёные на SQLite, а на PostgreSQL падают?

Диалект-специфичные вещи (FK, UNIQUE, `TRUNCATE ... CASCADE`,
`batch_alter_table`). В CI есть отдельный job `test-postgres`; локально
запускайте `TEST_DB_URL=postgresql+asyncpg://... pytest tests -v`. Подробнее:
[adr/0010-postgresql-vs-sqlite.md](adr/0010-postgresql-vs-sqlite.md),
[development/testing.md](development/testing.md).

### Как задеплоить на VPS?

Linux VPS с Docker Compose, домен с A-записью, `.env`, `acme.json` с правами
`600`, `docker compose up -d --build`. Пошагово —
[operations/deployment.md](operations/deployment.md) и
[VPS_CHECKLIST.md](VPS_CHECKLIST.md).

### Где смотреть логи и что делать при ошибках?

Логи — JSON в stdout (`docker compose logs api arq-worker`), в них есть
`request_id` и `stage`. Типовые проблемы — в таблице
[operations/troubleshooting.md](operations/troubleshooting.md), мониторинг —
в [operations/monitoring.md](operations/monitoring.md).

### Как добавить новую фичу?

Пошаговый пример — [development/adding-feature.md](development/adding-feature.md),
конвенции — [development/code-style.md](development/code-style.md).

## Связанные документы

- [user-guide.md](user-guide.md) — руководство пользователя
- [index.md](index.md) — навигация по документации
- [architecture.md](architecture.md) — как всё устроено
- [glossary.md](glossary.md) — термины
- [adr/README.md](adr/README.md) — индекс архитектурных решений
