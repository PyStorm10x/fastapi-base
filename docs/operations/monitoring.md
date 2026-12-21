# Мониторинг и логи

## TL;DR

Мониторинг сейчас — это JSON-логи приложения (с `request_id`, `stage`,
`voice_message_id`), `/health` (только «приложение живо»), статусы в Redis
`voice:{max_message_id}` (TTL 1 час) и логи ARQ-воркера. Метрик (Prometheus)
и трейсинга нет — в конце документа перечислено, что можно добавить. Все
логи приложения пишутся в stdout и доступны через `docker compose -f deploy/docker-compose.yml --env-file deploy/.env logs`.

## `/health`

`main.py:98–100`:

```python
@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}
```

Что он проверяет: **только что процесс FastAPI жив и отвечает**. Он не
обращается к PostgreSQL, Redis или ARQ — поэтому `{"status":"ok"}` не
означает, что БД и очередь работают. Если Redis недоступен, приложение всё
равно поднимается (с `arq_pool=None`, см. [ADR-0013](../adr/0013-503-on-arq-pool-none.md))
и `/health` отвечает `ok`, а webhook — `503`.

Проверка:

```bash
curl -k https://<DOMAIN>/health
# → {"status":"ok"}
```

## JSON-логи

Формат — `JsonFormatter` (`services/logging.py:23–39`). Поля:

| Поле | Откуда |
|---|---|
| `timestamp` | `datetime.now(UTC).isoformat()` |
| `level` | `INFO` / `WARNING` / `ERROR` |
| `logger` | имя логгера (`main`, `worker`, `max_integration.webhook`, `services.stt`, ...) |
| `event` | текст сообщения |
| `request_id` | из `request_id_var` (`ContextVar`) или `record.request_id` |
| `user_id`, `voice_message_id`, `task_id`, `stage`, `duration_ms` | если переданы через `extra={...}` (список `_EXTRA_FIELDS`) |
| `exc_info` | трассировка исключения, если есть |

`uvicorn.access` остаётся в своём формате и через `JsonFormatter` не
проходит (`services/logging.py:44–47`).

Идентификаторы и стадия обычно пишутся в текст `event` как
`voice_message_id=%s stage=...`, например:

```json
{"timestamp":"2026-12-18T10:00:00+00:00","level":"INFO","logger":"worker","event":"voice_message_id=1 stage=stt_done transcript_len=34","request_id":"..."}
```

Стадии в логах воркера/вебхука:

- webhook (`max_integration.webhook`): `stage=received`, `stage=ignored
  reason=update_type|no_voice|file_too_large|duplicate`,
  `stage=enqueued voice_message_id=...`, `stage=error invalid_json`,
  `stage=error arq_unavailable`;
- воркер (`worker`): `stage=download_failed`, `stage=stt_start`,
  `stage=stt_done transcript_len=...`, `stage=stt_failed`,
  `stage=llm_start`, `stage=llm_done`, `stage=llm_failed`,
  `stage=reply_sent task_id=...`.

## Что искать при проблемах

```bash
# Все ошибки API
docker compose -f deploy/docker-compose.yml --env-file deploy/.env logs api | grep '"level":"ERROR"'

# Все ошибки воркера
docker compose -f deploy/docker-compose.yml --env-file deploy/.env logs arq-worker | grep '"level":"ERROR"'

# Конкретная стадия
docker compose -f deploy/docker-compose.yml --env-file deploy/.env logs arq-worker | grep 'stage=stt_failed'
docker compose -f deploy/docker-compose.yml --env-file deploy/.env logs arq-worker | grep 'stage=llm_failed'
docker compose -f deploy/docker-compose.yml --env-file deploy/.env logs api | grep 'stage=error'

# Вся цепочка одного запроса по request_id
docker compose -f deploy/docker-compose.yml --env-file deploy/.env logs api arq-worker | grep '"request_id":"<uuid>"'

# Игнорированные webhook (не голос, дубликат, слишком большой файл)
docker compose -f deploy/docker-compose.yml --env-file deploy/.env logs api | grep 'stage=ignored'

# Отказы webhook 403/404/503 — по событиям в логах
docker compose -f deploy/docker-compose.yml --env-file deploy/.env logs api | grep 'arq_unavailable'
```

Если установлен `jq`:

```bash
docker compose -f deploy/docker-compose.yml --env-file deploy/.env logs api | jq 'select(.level=="ERROR")'
docker compose -f deploy/docker-compose.yml --env-file deploy/.env logs api arq-worker | jq 'select(.request_id=="<uuid>")'
```

## Redis: статусы голосовых

Статусы пишутся `services/voice_status.py::set_voice_status` в ключ
`voice:{max_message_id}`, TTL 1 час (`VOICE_STATUS_TTL_SECONDS = 3600`):

```json
{"status": "processing", "task_id": null}
{"status": "done", "task_id": 42}
{"status": "failed", "task_id": null}
```

Команды:

```bash
docker compose -f deploy/docker-compose.yml --env-file deploy/.env exec redis redis-cli keys 'voice:*'
docker compose -f deploy/docker-compose.yml --env-file deploy/.env exec redis redis-cli get 'voice:<max_message_id>'
docker compose -f deploy/docker-compose.yml --env-file deploy/.env exec redis redis-cli ttl 'voice:<max_message_id>'
```

Важно: запись best-effort — при недоступном Redis статуса может не быть, а
обработка при этом продолжится. Источник правды — БД (`voice_messages`,
`tasks`).

## ARQ-логи

Воркер — отдельный контейнер/процесс `arq-worker`. Как увидеть, что он
работает:

```bash
docker compose -f deploy/docker-compose.yml --env-file deploy/.env ps arq-worker                 # Up
docker compose -f deploy/docker-compose.yml --env-file deploy/.env logs -f arq-worker            # поток логов
docker compose -f deploy/docker-compose.yml --env-file deploy/.env logs arq-worker | grep 'stage=stt_start'
```

ARQ не имеет встроенного UI (Flower нет) — видно по логам задач и по
статусам в Redis. Если задачи в очереди накапливаются, а в логах воркера
тишина — проверьте, что контейнер `arq-worker` запущен и видит Redis/БД.

## PostgreSQL

```bash
# Последние голосовые и их транскрипты
docker compose -f deploy/docker-compose.yml --env-file deploy/.env exec postgres psql -U app -d app -c \
  "SELECT id, max_message_id, chat_id, created_at FROM voice_messages ORDER BY id DESC LIMIT 10;"

# Последние задачи
docker compose -f deploy/docker-compose.yml --env-file deploy/.env exec postgres psql -U app -d app -c \
  "SELECT id, user_id, voice_message_id, title, status FROM tasks ORDER BY id DESC LIMIT 10;"
```

## Docker Compose

```bash
COMPOSE="docker compose -f deploy/docker-compose.yml --env-file deploy/.env"
$COMPOSE ps                       # статусы и health
$COMPOSE logs --tail=100 api      # последние логи API
docker logs -f <traefik-container>          # сертификаты, роутеры (существующий Traefik)
docker logs <traefik-container> 2>&1 | grep -iE 'certificate|error'
```

## Метрики: пока нет

В проекте нет Prometheus/OpenTelemetry. Что можно добавить без больших
усилий:

- счётчик обработанных/упавших голосовых (по статусам из Redis или из БД);
- гистограмму времени стадий (`duration_ms` уже есть в `_EXTRA_FIELDS` —
  достаточно передавать `extra={"duration_ms": ...}`);
- `/health` с проверкой БД (`SELECT 1`) и Redis (`ping`) — но это меняет
  поведение, поэтому осознанно не сделано (см. выше);
- экспорт JSON-логов в Loki/ELK — формат уже готов к парсингу;
- healthcheck для `arq-worker` (в `deploy/docker-compose.yml` healthcheck уже
  есть у `postgres`, `redis` и `api`).

## Связанные документы

- [deployment.md](deployment.md) — деплой
- [troubleshooting.md](troubleshooting.md) — что делать при ошибках
- [security.md](security.md) — что не логируется
- [backup.md](backup.md) — бэкап
- [../guides/how-request-id-works.md](../guides/how-request-id-works.md)
- [../guides/how-arq-works.md](../guides/how-arq-works.md)
- [../adr/0012-structured-json-logging.md](../adr/0012-structured-json-logging.md)
- [../adr/0004-redis-single-instance.md](../adr/0004-redis-single-instance.md)
- Внешняя документация: Docker Compose — `https://docs.docker.com/compose/`;
  Redis CLI — `https://redis.io/docs/latest/develop/tools/cli/`.
