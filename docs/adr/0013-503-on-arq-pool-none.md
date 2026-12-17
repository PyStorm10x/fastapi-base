# ADR-0013: 503 при `arq_pool=None` (а не тихая потеря события)

- **Статус:** Accepted
- **Дата:** 2026-12-17
- **Связанные:** [ADR-0003](0003-arq-vs-celery.md), [ADR-0004](0004-redis-single-instance.md), [../operations/troubleshooting.md](../operations/troubleshooting.md), [../api/webhooks.md](../api/webhooks.md)

## Контекст

ARQ-пул создаётся при старте приложения в `lifespan` (`main.py:39–45`).
Если Redis недоступен на старте, `create_pool` бросает исключение, и
приложение не должно падать — оно должно подняться и обслуживать то, что
может (например, `/health`, портал). Но тогда webhook не сможет поставить
задачу в очередь. Варианты: молча вернуть `200 {"ok": true}` (событие
потеряно), упасть на старте или вернуть ошибку, чтобы MAX повторил
доставку.

## Решение

Если пул не создан, `app.state.arq_pool = None` (с warning в лог),
а webhook проверяет это перед постановкой в очередь и возвращает **503**:

- `main.py:37–45`: комментарий и `try/except` вокруг `create_pool`;
  при ошибке — `logger.warning("ARQ pool is unavailable at startup: %s", exc)`
  и `app.state.arq_pool = None`;
- `max_integration/webhook.py:188–198`:
  ```python
  arq_pool = getattr(request.app.state, "arq_pool", None)
  if arq_pool is None:
      logger.error("webhook user_id=%s mid=%s stage=error arq_unavailable", ...)
      raise HTTPException(
          status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
          detail="Queue unavailable",
      )
  ```
- важно: проверка `arq_pool is None` стоит **после** записи `voice_messages`
  и проверки дубликата (`строки 146–186`), поэтому при повторной доставке
  webhook после восстановления Redis запись уже существует и не создаётся
  заново (см. [ADR-0008](0008-idempotency-voice-message-id.md));
- тест: `tests/test_webhook.py::test_arq_unavailable_returns_503_and_retry_enqueues`.

## Последствия

### Положительные

- Событие не теряется: MAX видит 5xx и повторяет доставку позже
  (at-least-once), идемпотентность защищает от дублей.
- Приложение стартует даже без Redis — портал и `/health` доступны.
- Ошибка видна в логах (`stage=error arq_unavailable`) и в мониторинге.

### Отрицательные

- Webhook отвечает 503, пока Redis не поднимется; MAX может исчерпать
  ретраи за это время — тогда голосовое придётся отправить заново.
- В dev без Redis старт занимает ~11 секунд (ретраи `create_pool`), затем
  приложение поднимается с `arq_pool=None` (README «Ограничения»).

### Нейтральные

- Статус `voice:{mid}` в Redis после успешного enqueue пишется best-effort
  (`webhook.py:204–209`) — если Redis «мигнул», статус может отсутствовать.

## Рассмотренные альтернативы

### Альтернатива A: Вернуть 200 и потерять событие
- Плюсы: MAX не ретраит, меньше запросов.
- Минусы: голосовое молча пропадает — пользователь ждёт задачу, которой
  нет.
- Почему отклонена: противоречит надёжности обработки.

### Альтернатива B: Падать на старте без Redis
- Плюсы: ошибка сразу видна.
- Минусы: недоступен весь сервис, включая `/health` и портал; в dev неудобно.
- Почему отклонена: деградация вместо полного отказа предпочтительнее.

### Альтернатива C: Отложенная очередь в памяти до появления Redis
- Плюсы: webhook отвечает 200.
- Минусы: теряется при рестарте процесса, сложный код, дубли при
  повторной доставке.
- Почему отклонена: сложность без реальной выгоды.

## Ссылки и связанные документы

- Код: [`main.py`](../../main.py), [`max_integration/webhook.py`](../../max_integration/webhook.py), [`tests/test_webhook.py`](../../tests/test_webhook.py)
- Документация: FastAPI — [Response Status Code / HTTPException](https://fastapi.tiangolo.com/tutorial/handling-errors/); ARQ — [create_pool](https://arq-docs.helpmanual.io/#arq.connections.create_pool)
- Связанные ADR: [ADR-0003](0003-arq-vs-celery.md), [ADR-0004](0004-redis-single-instance.md), [ADR-0008](0008-idempotency-voice-message-id.md)
