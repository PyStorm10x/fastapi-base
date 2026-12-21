# ADR-0003: ARQ вместо Celery для очереди задач

- **Статус:** Accepted
- **Дата:** 2026-12-17
- **Связанные:** [ADR-0004](0004-redis-single-instance.md), [../guides/how-arq-works.md](../guides/how-arq-works.md), [../guides/how-idempotency-works.md](../guides/how-idempotency-works.md)

## Контекст

Webhook от MAX должен отвечать быстро: MAX ретраит доставку, если ответ
задерживается, а обработка голосового (скачивание файла → STT → GigaChat →
ответ в MAX → событие WebSocket) занимает секунды. Значит, обработку нужно
вынести в фоновый воркер.

Требования:
- воркер полностью асинхронный (STT/LLM/MAX API — async httpx);
- уже есть Redis (для Pub/Sub WebSocket и статусов `voice:{mid}`);
- одна задача `process_voice` с возможностью постановки из async FastAPI;
- минимум инфраструктуры для одного разработчика.

## Решение

Очередь — **ARQ** (async Redis queue) с одним Redis-инстансом:

- `WorkerSettings` в `worker.py:273–277`: `functions = [process_voice]`,
  `on_startup = startup`, `on_shutdown = shutdown`,
  `redis_settings = RedisSettings.from_dsn(settings.redis_url)`;
- постановка задачи из webhook: `arq_pool.enqueue_job("process_voice",
  voice_message.id, request_id)` (`max_integration/webhook.py:201–203`);
- пул ARQ создаётся в `lifespan` FastAPI (`main.py:39–45`) и лежит в
  `app.state.arq_pool`; если Redis недоступен — `None` и webhook отвечает 503
  (см. [ADR-0013](0013-503-on-arq-pool-none.md));
- запуск воркера — `arq worker.WorkerSettings` (в `deploy/docker-compose.yml`
  сервис `arq-worker`).

## Последствия

### Положительные

- Асинхронные задачи «из коробки» — `async def process_voice(ctx, ...)`
  выполняется в том же стиле, что и FastAPI.
- Нет отдельного брокера (RabbitMQ) — используется тот же Redis.
- Простая конфигурация: один класс `WorkerSettings` и один `startup` для
  зависимостей в `ctx`.
- `ctx` удобно использовать для `session_factory`, `max_client`,
  `llm_client`, `stt_provider`, `redis` (`worker.py:243–258`).

### Отрицательные

- ARQ менее популярен, чем Celery: меньше готовых решений (нет Flower,
  меньше статей).
- Нет встроенных chains/chords — для двух шагов обработки это не нужно, но
  если появятся сложные пайплайны, придётся писать вручную.
- Нет встроенного мониторинга очереди — смотрим логи воркера и Redis
  (`../operations/monitoring.md`).

### Нейтральные

- `tenacity` есть в `requirements.txt`, но retry реализован своим
  `services/retry.py::retry_async` — так проще управлять классификацией
  retryable-ошибок.

## Рассмотренные альтернативы

### Альтернатива A: Celery
- Плюсы: индустриальный стандарт, Flower для мониторинга, chains/chords,
  большое сообщество.
- Минусы: синхронные воркеры (async-задачи требуют обёрток), больше
  инфраструктуры (брокер + result backend), оверинжиниринг для одной задачи
  `process_voice`.
- Почему отклонена: проект полностью async; Celery добавил бы
  синхронный слой и лишние сервисы.

### Альтернатива B: RQ (Redis Queue)
- Плюсы: простой, понятный, на Redis.
- Минусы: синхронные воркеры, нет нативного async.
- Почему отклонена: обработка использует async httpx и async SQLAlchemy.

### Альтернатива C: FastAPI `BackgroundTasks`
- Плюсы: ноль инфраструктуры.
- Минусы: задача выполняется в процессе API, теряется при рестарте
  контейнера; не подходит для длительной обработки и не даёт ретраев;
  webhook всё равно ждал бы завершения фоновой задачи перед освобождением
  ресурсов.
- Почему отклонена: обработка в секунды, рестарт контейнера — норма при
  деплое; потеря голосовых недопустима.

### Альтернатива D: Отдельный воркер на `asyncio.Queue` в памяти
- Плюсы: просто.
- Минусы: очередь в памяти процесса, не переживает рестарт, не видна
  другому процессу.
- Почему отклонена: то же, что и `BackgroundTasks`.

## Ссылки и связанные документы

- Код: [`worker.py`](../../worker.py), [`max_integration/webhook.py`](../../max_integration/webhook.py), [`main.py`](../../main.py), [`requirements.txt`](../../requirements.txt), [`deploy/docker-compose.yml`](../../deploy/docker-compose.yml)
- Документация: ARQ — [README / WorkerSettings](https://arq-docs.helpmanual.io/), [enqueue_job](https://arq-docs.helpmanual.io/#arq.connections.ArqRedis.enqueue_job)
- Связанные ADR: [ADR-0004](0004-redis-single-instance.md), [ADR-0013](0013-503-on-arq-pool-none.md)
