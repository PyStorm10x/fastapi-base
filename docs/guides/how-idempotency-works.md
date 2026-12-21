# Как работает идемпотентность

## TL;DR

В проекте три уровня защиты от дублей: (1) `voice_messages.max_message_id`
UNIQUE — повторная доставка webhook не создаёт вторую запись; (2)
`tasks.voice_message_id` UNIQUE — повторный `process_voice` не создаёт вторую
задачу; (3) ключ `voice:{max_message_id}` в Redis — статус для портала
(best-effort, на дубли не влияет). Источник правды — ограничения БД;
Redis может терять данные без последствий для идемпотентности.

## Проблема

MAX доставляет webhook «at least once»: при таймауте или ошибке ответа он
может прислать то же событие повторно. ARQ может перезапустить задачу после
рестарта воркера. Без защиты это означало бы:
- несколько записей `voice_messages` для одного голосового;
- несколько задач в списке портала из одного голосового;
- повторные ответы в MAX пользователю.

## Как устроено

### Уровень 1: `voice_messages.max_message_id` UNIQUE

`max_integration/models.py:16–18`:

```python
max_message_id: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
```

В webhook (`max_integration/webhook.py:146–173`):

```python
voice_message = await session.scalar(
    select(VoiceMessage).where(VoiceMessage.max_message_id == max_message_id)
)
if voice_message is None:
    voice_message = VoiceMessage(user_id=user_id, max_message_id=max_message_id, ...)
    session.add(voice_message)
    try:
        await session.commit()
        await session.refresh(voice_message)
    except IntegrityError:
        await session.rollback()
        voice_message = await session.scalar(
            select(VoiceMessage).where(VoiceMessage.max_message_id == max_message_id)
        )
elif voice_message.chat_id is None and chat_id_str is not None:
    voice_message.chat_id = chat_id_str
    await session.commit()
```

Приём «INSERT + `IntegrityError` + `rollback` + повторный SELECT» выбран
специально: он работает и на SQLite, и на PostgreSQL (в отличие от
`ON CONFLICT` с диалект-специфичным синтаксисом).

Если запись уже была, но `chat_id` не был известен — дозаполняется при
повторе.

### Уровень 2: `tasks.voice_message_id` UNIQUE

`tasks_app/models.py:33–35`:

```python
voice_message_id: Mapped[int | None] = mapped_column(
    ForeignKey("voice_messages.id"), nullable=True, unique=True
)
```

Проверка в **webhook** (`max_integration/webhook.py:177–186`):

```python
existing_task = await tasks_repository.get_by_voice_message_id(
    session, voice_message.id
)
if existing_task is not None:
    logger.info("webhook user_id=%s mid=%s stage=ignored reason=duplicate", ...)
    return {"ok": True}
```

Проверка в **воркере** (`worker.py:84–93`):

```python
existing = await tasks_repository.get_by_voice_message_id(session, voice_message_id)
if existing is not None:
    logger.info("voice_message_id=%s already processed task_id=%s", ...)
    return
```

И финальная защита при `INSERT` (`worker.py:189–198`):

```python
try:
    await session.commit()
    await session.refresh(task)
except IntegrityError:
    await session.rollback()
    logger.warning("voice_message_id=%s concurrent duplicate task", voice_message_id)
    return
```

Если задача уже создана — повторный `process_voice` выходит до скачивания
файла, STT и LLM. Если два воркера одновременно дошли до `INSERT` — один
упадёт на UNIQUE, сделает `rollback` и выйдет.

**Важно:** пока задачи ещё нет (воркер не успел/не запущен), повторная
доставка webhook **снова делает `enqueue_job`** — это зафиксировано
комментарием в тесте `test_duplicate_creates_single_voice_message`
(`tests/test_webhook.py:180–181`). Дубль окончательно отсекает воркер.

### Уровень 3: статус в Redis (best-effort)

`services/voice_status.py`:

- ключ `voice:{max_message_id}` (`voice_status_key`, строка 11);
- значение — JSON `{"status": "...", "task_id": ...}`, TTL
  `VOICE_STATUS_TTL_SECONDS = 3600` (строка 7);
- статусы: `processing` (ставит webhook после `enqueue_job`), `done`
  (воркер, с `task_id`), `failed` (воркер при любой ошибке);
- `set_voice_status` при `redis is None` возвращает `False`; ошибки Redis
  ловятся и логируются warning — обработка не падает.

Этот уровень **не участвует** в защите от дублей: он только показывает
состояние обработки (например, для отладки через `redis-cli get
'voice:<mid>'`).

### Схема

```mermaid
flowchart TD
    A["MAX присылает webhook"] --> B{"voice_messages<br/>max_message_id есть?"}
    B -->|нет| C["INSERT voice_messages"]
    B -->|да| D["используем существующую"]
    C --> E["commit / IntegrityError → rollback + SELECT"]
    E --> F{"Задача с этим<br/>voice_message_id есть?"}
    D --> F
    F -->|да| Z["200 {ok: true}, без enqueue"]
    F -->|нет| G["enqueue_job process_voice"]
    G --> H["Воркер: задача есть? (get_by_voice_message_id)"]
    H -->|да| Z2["выход"]
    H -->|нет| I["STT → LLM → INSERT tasks"]
    I -->|IntegrityError| Z2
    I --> J["задача создана"]
```

## Как это тестируется

| Тест | Что проверяет |
|---|---|
| `tests/test_webhook.py::test_duplicate_creates_single_voice_message` | Два одинаковых webhook → одна `voice_messages` |
| `tests/test_webhook.py::test_arq_unavailable_returns_503_and_retry_enqueues` | 503 при `arq_pool=None`, повтор после восстановления ставит задачу с тем же `voice_message.id` |
| `tests/test_stt_llm.py::test_process_voice_second_call_is_idempotent` | Два вызова `process_voice` → одна задача и один ответ в MAX |
| `tests/test_stt_llm.py::test_duplicate_max_message_id_webhook_and_worker` | Сквозной сценарий: webhook ×2 + воркер ×2 → одна задача |
| `tests/test_worker_events.py::test_webhook_duplicate_with_existing_task_does_not_enqueue` | Повторный webhook при уже существующей задаче не ставит задачу в очередь |

## Что было бы без каждого уровня

- **Без `voice_messages.max_message_id` UNIQUE:** каждый повтор webhook
  создавал бы новую запись `voice_messages` и ставил бы новую задачу в
  очередь (каждая с новым `voice_message_id`, поэтому UNIQUE на `tasks` не
  помог бы).
- **Без `tasks.voice_message_id` UNIQUE:** повторный запуск `process_voice`
  (рестарт воркера, повторная доставка webhook) создавал бы вторую задачу и
  повторно отправлял ответ в MAX.
- **Без Redis-статуса:** обработка работает так же; пропадает только
  диагностическое отображение состояния (`processing`/`done`/`failed`).

## Где в коде

| Файл | Что делает |
|---|---|
| `max_integration/models.py` | `VoiceMessage.max_message_id` UNIQUE |
| `max_integration/webhook.py` | INSERT + `IntegrityError`, проверка `get_by_voice_message_id`, `enqueue_job`, статус `processing` |
| `tasks_app/models.py` | `Task.voice_message_id` UNIQUE + FK |
| `tasks_app/repository.py` | `get_by_voice_message_id` |
| `worker.py` | ранний выход, `IntegrityError` при `INSERT tasks`, статусы `done`/`failed` |
| `services/voice_status.py` | `voice_status_key`, `set_voice_status`, TTL |
| `migrations/versions/f6b2c5d4e9a3_add_chat_id_and_voice_message_id.py` | миграция: `tasks.voice_message_id` + FK + UNIQUE |

## Частые ловушки

- **Ловушка 1:** считать, что webhook не поставит задачу повторно, если
  задача ещё не создана.
  - Почему: `get_by_voice_message_id` вернёт `None`, и `enqueue_job`
    выполнится снова (запись `voice_messages` та же, `voice_message.id` тот
    же).
  - Как избежать: полагаться на воркер (уровень 2); тест
    `test_duplicate_creates_single_voice_message` явно фиксирует это
    поведение.
- **Ловушка 2:** заменить `INSERT + IntegrityError` на `ON CONFLICT` без
  проверки диалекта.
  - Почему: синтаксис различается в SQLite и PostgreSQL; CI гоняет оба.
  - Как избежать: оставить переносимый приём или делать ветвление по
    диалекту.
- **Ловушка 3:** сделать `max_message_id` UNIQUE в паре с `user_id` «на
  всякий случай».
  - Почему: в MAX `mid` уникален глобально; текущая схема уже это
    предполагает. Смена ограничения потребует миграции.
  - Как избежать: обсудить с автором, если появится реальный кейс.
- **Ловушка 4:** ждать, что после физического удаления задачи защита
  уровня 2 (`tasks.voice_message_id` UNIQUE) сохранится.
  - Почему: запись с `voice_message_id` исчезает, и повторный запуск
    обработки того же `voice_message_id` создаст задачу заново. По
    [ADR-0015](../adr/0015-soft-delete-tasks.md) задачи удаляются физически;
    на практике от дублей защищают уровень 1 (`voice_messages.max_message_id`
    UNIQUE) и `max_tries=1` у джоба `process_voice`.
  - Как избежать: не перезапускать джоб вручную после удаления задачи.

## Как отладить

- `pytest tests/test_webhook.py -k duplicate_creates_single_voice_message -v`
- `pytest tests/test_stt_llm.py -k process_voice_second_call_is_idempotent -v`
- `pytest tests/test_stt_llm.py -k duplicate_max_message_id -v`
- `pytest tests/test_worker_events.py -k duplicate_with_existing_task -v`
- `psql ... -c "SELECT max_message_id, count(*) FROM voice_messages GROUP BY 1 HAVING count(*) > 1;"`
  — дублей быть не должно.
- `psql ... -c "SELECT voice_message_id, count(*) FROM tasks WHERE voice_message_id IS NOT NULL GROUP BY 1 HAVING count(*) > 1;"`
  — дублей быть не должно.
- `docker compose -f deploy/docker-compose.yml --env-file deploy/.env logs api | grep 'reason=duplicate'`.

## Как расширить

- **Идемпотентность других операций** (например, `POST /tasks` с клиентским
  ключом): добавить колонку `client_request_id` с UNIQUE и обрабатывать
  `IntegrityError` тем же приёмом.
- **Гарантированная доставка событий**: Redis Streams / outbox — не влияет
  на идемпотентность обработки, но закрывает потерю WS-событий.
- **Хранение истории статусов**: сейчас только Redis с TTL 1 час; можно
  писать статусы в отдельную таблицу.

## Связанные документы

- [how-max-bot-works.md](how-max-bot-works.md)
- [how-arq-works.md](how-arq-works.md)
- [how-websocket-works.md](how-websocket-works.md)
- [../adr/0008-idempotency-voice-message-id.md](../adr/0008-idempotency-voice-message-id.md)
- [../adr/0015-soft-delete-tasks.md](../adr/0015-soft-delete-tasks.md) — физическое удаление задач
- [../adr/0013-503-on-arq-pool-none.md](../adr/0013-503-on-arq-pool-none.md)
- Внешняя документация: SQLAlchemy —
  `https://docs.sqlalchemy.org/en/20/orm/session_transaction.html`;
  PostgreSQL — `https://www.postgresql.org/docs/current/ddl-constraints.html`.
