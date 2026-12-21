# ADR-0004: Один Redis — кэш статусов, очередь ARQ и Pub/Sub

- **Статус:** Accepted
- **Дата:** 2026-12-17
- **Связанные:** [ADR-0003](0003-arq-vs-celery.md), [ADR-0009](0009-websocket-auth-query-param.md), [../guides/how-websocket-works.md](../guides/how-websocket-works.md), [../guides/how-idempotency-works.md](../guides/how-idempotency-works.md)

## Контекст

Проекту нужны три разные «шины»:
1. Очередь задач для ARQ-воркера.
2. Доставка событий от воркера к WebSocket-соединениям в процессе FastAPI
   (воркер — отдельный процесс, локальный `ConnectionManager` ему недоступен).
3. Статус обработки голосового (`processing` / `done` / `failed`) для портала.

Держать три отдельных сервиса (брокер, pub/sub, кэш) для MVP с одним
разработчиком — лишняя эксплуатационная нагрузка.

## Решение

Все три функции выполняет один экземпляр Redis (`deploy/docker-compose.yml`,
`redis:7-alpine`, `--appendonly yes`):

- **Очередь ARQ** — `RedisSettings.from_dsn(settings.redis_url)` в
  `worker.py:277` и `main.py:40–42`;
- **Pub/Sub для WebSocket** — канал `WS_CHANNEL = "ws:events"`
  (`max_integration/events.py:10`): воркер публикует через
  `redis.publish(WS_CHANNEL, payload)` (`worker.py:236`), FastAPI читает
  в `subscriber_loop` (`main.py:51–53`), который вызывает
  `ws_manager.publish_local` (`main.py:30–31`);
- **Статусы голосовых** — ключи `voice:{max_message_id}` с TTL 3600 с
  (`services/voice_status.py:7–11`), запись best-effort через
  `set_voice_status`.

Единый клиент FastAPI создаётся в `lifespan` (`main.py:50`,
`_create_redis()`), воркер создаёт свой клиент в `startup` (`worker.py:255`).
`redis_db.py` содержит модульный `redis_client` / `get_redis`.

## Последствия

### Положительные

- Один сервис для эксплуатации и бэкапа (`redis_data` volume, AOF включён).
- События WebSocket не требуют отдельного брокера: воркер и API общаются
  через Redis, который уже есть.
- Статусы голосовых с TTL не растут бесконечно.

### Отрицательные

- **Pub/Sub не гарантирует доставку**: если FastAPI был отключён в момент
  `PUBLISH`, событие потеряно. Портал компенсирует это переподключением
  WebSocket с backoff и перезагрузкой данных при каждом событии и при
  открытии вкладки (`static/js/portal.js`).
- Отказ Redis ломает сразу всё: webhook отвечает 503
  ([ADR-0013](0013-503-on-arq-pool-none.md)), статусы не пишутся, WS-события
  не доставляются. При этом БД остаётся источником правды.
- Очередь ARQ и Pub/Sub делят один Redis — при высокой нагрузке ключи и
  сообщения конкурируют за память.

### Нейтральные

- При недоступном Redis `set_voice_status` возвращает `False` и пишет
  warning (`services/voice_status.py:30–34`), а webhook всё равно ставит
  задачу в очередь — статус best-effort.

## Рассмотренные альтернативы

### Альтернатива A: Redis (ARQ) + отдельный Redis для Pub/Sub + Memcached для статусов
- Плюсы: изоляция нагрузки.
- Минусы: три сервиса, три бэкапа, три точки отказа.
- Почему отклонена: оверинжиниринг для MVP.

### Альтернатива B: Redis Streams для событий
- Плюсы: гарантированная доставка, consumer groups, история.
- Минусы: сложнее код (ack, pending, trimming), больше тестов.
- Почему отклонена: для MVP потеря события компенсируется периодическим
  обновлением списка задач; Streams — в future work (README).

### Альтернатива C: Outbox-таблица в PostgreSQL вместо Pub/Sub
- Плюсы: транзакционная гарантия доставки.
- Минусы: нужен отдельный поллер, задержка доставки, больше кода.
- Почему отклонена: та же причина — сложность для MVP.

### Альтернатива D: Прямая рассылка из воркера по WebSocket
- Плюсы: нет Redis Pub/Sub.
- Минусы: `ConnectionManager` живёт в памяти процесса FastAPI, воркер —
  отдельный процесс; пришлось бы держать сокеты в воркере или пересылать их.
- Почему отклонена: архитектурно несовместимо с разделением процессов.

## Ссылки и связанные документы

- Код: [`redis_db.py`](../../redis_db.py), [`services/voice_status.py`](../../services/voice_status.py), [`max_integration/events.py`](../../max_integration/events.py), [`tasks_app/websocket.py`](../../tasks_app/websocket.py), [`main.py`](../../main.py), [`worker.py`](../../worker.py), [`deploy/docker-compose.yml`](../../deploy/docker-compose.yml)
- Документация: Redis — [Pub/Sub](https://redis.io/docs/latest/develop/interact/pubsub/), [EXPIRE](https://redis.io/docs/latest/commands/expire/)
- Связанные ADR: [ADR-0003](0003-arq-vs-celery.md), [ADR-0009](0009-websocket-auth-query-param.md), [ADR-0013](0013-503-on-arq-pool-none.md)
