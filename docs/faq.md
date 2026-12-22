# Частые вопросы (FAQ)

## TL;DR

Ответы на вопросы двух аудиторий: пользователей портала (мастеров/менеджеров)
и разработчиков/деплойщиков. Каждый ответ — коротко, со ссылкой на документ,
где есть подробности.

## Я мастер / пользователь

### Как зарегистрироваться без email и пароля?

Откройте общего MAX-бота «Слово в дело» и отправьте `/start` — бот создаст
аккаунт, привязанный к вашему MAX-профилю (один MAX-пользователь — один
аккаунт), и пришлёт логин, пароль и кнопку «Открыть портал». Кнопка сразу
входит в аккаунт на портале. В меню бота есть кнопки «Задачи» (список
актуальных задач) и «О проекте», а также команды `/portal`, `/tasks`,
`/about`, `/reset_password`, `/delete`, `/stimul`, `/advice`. Подробнее:
[user-guide.md](user-guide.md#регистрация-и-вход-через-max-бота).

### Как удалить аккаунт?

В чате с ботом отправьте `/delete` и нажмите «Да, удалить». Аккаунт, задачи
и сообщения удаляются безвозвратно; после этого `/start` создаст новый
аккаунт.

### Почему бот не отвечает?

Проверьте по порядку: бот подключён и активен (`GET /settings/max` →
`"is_active": true`, `"has_token": true` для своего бота; для общего бота —
заданы `MAX_BOT_TOKEN`/`MAX_WEBHOOK_SECRET`), вы пишете в личный диалог
боту (общему или своему), сообщение — голосовое, текстовое, изображение
(чек) или документ (PDF, DOCX, TXT, CSV, XLSX). Если всё так, возможно,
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

В режиме «свой бот у пользователя» — нет: один пользователь портала = один
MAX-бот (`max_bots.user_id` UNIQUE). Повторное сохранение настроек обновляет
того же бота. Это ограничение продукта; подробнее —
[adr/0005-multitenancy-one-bot-per-user.md](adr/0005-multitenancy-one-bot-per-user.md).
Для демонстрации/портфолио есть **общий бот** (`MAX_BOT_TOKEN`): один бот на
всё приложение, аккаунты создаются в чате по MAX `user_id` — тогда
пользователю не нужно подключать своего бота.

### Что если я удалил задачу?

Задача удаляется физически и в архив не попадает: `DELETE /tasks/{id}`
удаляет запись из БД, а портал публикует WS-событие `task_deleted` и сразу
убирает её из списка. Повторное создание задачи из того же голосового
защищено уникальностью `voice_messages.max_message_id` и `max_tries=1` у
джоба обработки. Подробнее:
[adr/0015-soft-delete-tasks.md](adr/0015-soft-delete-tasks.md).

### Безопасно ли хранить токен бота?

Да: `bot_token` и `webhook_secret` вводятся через `PUT /settings/max`,
хранятся в базе в зашифрованном виде (Fernet), а через API наружу не
отдаются — только флаг `has_token`. В `.env`/`deploy/.env` их писать не
нужно. Для расшифровки нужен ключ `FERNET_KEY`, который лежит в `.env`
(локально) или `deploy/.env` (на сервере), а не в базе. Подробнее:
[adr/0007-fernet-encryption.md](adr/0007-fernet-encryption.md).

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

На вкладке «Задачи» у каждой карточки есть кнопки: кружок — отметка
«выполнено», карандаш — редактирование (название, описание, срок,
ответственный), корзина — удаление с подтверждением (удаляется физически,
без архива). Примеры API (`PATCH /tasks/{id}`, `DELETE /tasks/{id}`) — в
[user-guide.md](user-guide.md#редактирование-отметка-выполнено-удаление) и
[api/tasks.md](api/tasks.md).

### Что за вкладка «Канбан» и чем она отличается от задач?

Это дополнительный инструмент планирования, не связанный с задачами: своя
доска с четырьмя классическими колонками («Бэклог», «В работе», «На проверке»,
«Готово»), названия колонок настраиваются кнопкой «Колонки». Карточки
создаются кнопкой «+» в нужной колонке, редактируются, удаляются и
перетаскиваются между колонками (на телефоне — стрелками). API —
`/kanban*`, см. [api/kanban.md](api/kanban.md).

### Можно ли исправить распознанный чек?

Да. На вкладке «Финансы» у каждой операции есть кнопка-карандаш: можно
поправить тип (доход/расход), сумму, валюту, дату, категорию, контрагента,
способ оплаты и описание (`PATCH /tasks/{id}/finance/{index}`). Строку также
можно удалить корзиной.

### Можно ли отправить текст вместо голоса?

Да: webhook принимает текстовые сообщения (`message.body.text`, 1..4096
символов) с `message_type="text"`. Воркер берёт `text_content` как
`transcript` и дальше делает обычный `llm.extract` по выбранному шаблону —
STT и vision не вызываются. Пустой/пробельный текст или длиннее 4096
символов → `400`, сообщение без текста и без вложения → `200 ignored`.
Подробнее: [guides/how-media-and-finance-work.md](guides/how-media-and-finance-work.md),
[api/webhooks.md](api/webhooks.md).

### Как загрузить чек?

Отправьте фото чека (`image`/`photo`) или документ (`document`/`file`): PDF,
DOCX, TXT, CSV, XLSX. Для фото текст извлекает GigaChat Vision или tesseract
(`VisionProvider`); для PDF — сначала `pypdf` (текстовый слой), а если текст
пустой/короткий — OCR через vision; для XLSX — `openpyxl` (значения, не
формулы, лимиты 5 листов × 500 строк × 50 колонок). Результат виден в
портале: шаблон `task_finance` по умолчанию сам распознаёт, задача это,
операция или и то и другое; операции показываются во вкладке «Финансы».
Повторно отправленный тот же чек не дублируется. Подробнее:
[guides/how-media-and-finance-work.md](guides/how-media-and-finance-work.md),
[adr/0019-document-parsing.md](adr/0019-document-parsing.md).

### Можно ли прислать старый .xls?

Нет, `.xls` осознанно не поддерживается (ADR-0019): `xlrd` — legacy, а
конвертация в XLSX тривиальна. Webhook `.xls` примет (200), но воркер
отклонит и ответит в MAX «XLS не поддерживается, пришлите файл в формате
XLSX», задача не создаётся. Пересохраните файл как `.xlsx`.

### Где посмотреть финансы?

В портале на вкладке **«Финансы»**: сводка «Доходы / Расходы / Баланс» и
таблица операций `Тип | Сумма | Валюта | Категория | Контрагент | Дата`;
каждую строку можно отредактировать (карандаш) или удалить (корзина, с
подтверждением). Операции
появляются из чеков, выписок и сообщений (шаблон `task_finance`, в том числе
старые задачи `finance`). Во вкладке «Задачи» финансовые операции не
дублируются. Агрегация и отчёты (суммы за период, по категориям) — future
work: `extracted_data` — JSON без индексов. Подробнее:
[adr/0018-finance-extraction.md](adr/0018-finance-extraction.md).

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
`.env.example`). Подробнее:
[guides/how-stt-works.md](guides/how-stt-works.md).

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

Linux VPS с Docker и существующим Traefik, домен с A-записью, заполненный
`deploy/.env`, сеть Traefik (`web`). Деплой — push в `main` или
`bash deploy/deploy.sh`. Пошагово — [operations/deployment.md](operations/deployment.md)
и [VPS_CHECKLIST.md](VPS_CHECKLIST.md).

### Где смотреть логи и что делать при ошибках?

Логи — JSON в stdout (`docker compose -f deploy/docker-compose.yml --env-file deploy/.env logs api arq-worker`),
в них есть `request_id` и `stage`. Типовые проблемы — в таблице
[operations/troubleshooting.md](operations/troubleshooting.md), мониторинг —
в [operations/monitoring.md](operations/monitoring.md).

### Можно ли использовать продукт для отдела продаж / стройки / производства?

Да: схема извлечения сменная. Пользователь выбирает шаблон в настройках
(`PUT /settings/template`): `task_finance` (задачи и финансы — по умолчанию,
бот сам различает задачу, чек и комбинацию), `crm_activity`
(CRM-активность), `field_report` (полевой отчёт), `shift_handover`
(передача смены). Один движок (голос/текст/изображение/документ → transcript
→ LLM → БД → портал) обслуживает все шаблоны, полный payload виден в портале
в блоке «Дополнительные поля».
Подробнее: [guides/how-extraction-templates-work.md](guides/how-extraction-templates-work.md),
[guides/how-media-and-finance-work.md](guides/how-media-and-finance-work.md),
[adr/0016-extraction-templates.md](adr/0016-extraction-templates.md),
[adr/0018-finance-extraction.md](adr/0018-finance-extraction.md).

### Как добавить свой шаблон извлечения?

Пока только через код: новая Pydantic-модель с `extra="forbid"` в
`services/extraction_templates.py`, запись в `TEMPLATES`, ветка маппинга в
`services/extraction_mapping.py` и тесты; миграция БД не нужна. Кастомные
схемы от пользователя — future work. Пошагово:
[guides/how-extraction-templates-work.md](guides/how-extraction-templates-work.md#как-расширить-добавить-новый-шаблон).

### Почему JSON/JSONB, а не отдельные таблицы под каждый шаблон?

Отдельные таблицы требуют миграции на каждый новый шаблон и ломают «один
движок», а EAV — тяжёл в запросах и не имеет типов. Гибрид `Task` + JSON
payload + `template_type` + реестр Pydantic-схем даёт один движок и
обратную совместимость. Подробнее:
[adr/0016-extraction-templates.md](adr/0016-extraction-templates.md).

### Как добавить новую фичу?

Пошаговый пример — [development/adding-feature.md](development/adding-feature.md),
конвенции — [development/code-style.md](development/code-style.md).

## Связанные документы

- [user-guide.md](user-guide.md) — руководство пользователя
- [index.md](index.md) — навигация по документации
- [architecture.md](architecture.md) — как всё устроено
- [glossary.md](glossary.md) — термины
- [adr/README.md](adr/README.md) — индекс архитектурных решений
