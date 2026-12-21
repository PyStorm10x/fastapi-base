# ADR-0006: STTProvider — абстракция с fallback

- **Статус:** Accepted
- **Дата:** 2026-12-17
- **Связанные:** [ADR-0003](0003-arq-vs-celery.md), [../guides/how-stt-works.md](../guides/how-stt-works.md), [../guides/how-arq-works.md](../guides/how-arq-works.md)

## Контекст

Распознавание речи — внешняя зависимость с нестабильными условиями:
SaluteSpeech (Сбер) прекратил продажу новых пакетов физлицам и ограничил
юрлиц; GigaAM может быть развёрнут локально, но требует своего сервиса;
в тестах нужен детерминированный ответ без сети. Если зашить конкретный
провайдер в воркер, смена провайдера потребует правок бизнес-логики.

## Решение

В `services/stt.py` введён интерфейс `STTProvider(ABC)` с методом
`async def transcribe(self, file_bytes: bytes, mime: str) -> str`
(строки 18–21). Реализации:

- `StubProvider` — возвращает детерминированный `STUB_TRANSCRIPT`
  (используется при `STT_PROVIDER=stub` и в тестах);
- `GigaAMProvider` — POST на `{GIGAAM_URL}/transcribe`
  (по умолчанию `http://localhost:8001`, строки 34–70);
- `SaluteSpeechProvider` — POST на `https://smartspeech.sber.ru/rest/v1/speech:recognize`
  с `Authorization: Bearer <SALUTE_API_KEY>` (строки 73–115);
- `FallbackProvider` — пробует `primary`, при любой ошибке — `secondary`;
  если упали оба — `STTUnavailable` (строки 151–167).

Фабрика `get_stt_provider()` (строки 126–148) собирает цепочку по
`STT_PROVIDER`:
- `stub` → `StubProvider`;
- `gigaam` → `GigaAMProvider` (+ `FallbackProvider` с SaluteSpeech, если
  задан `SALUTE_API_KEY`);
- `salutespeech` → `FallbackProvider(SaluteSpeech, GigaAM)`;
- неизвестное значение → warning и `StubProvider`.

Воркер получает провайдер из `ctx["stt_provider"]` (`worker.py:253`) и при
`STTUnavailable` ставит статус `failed`, отвечает пользователю
`MSG_RETRY` и не повторяет задачу (`worker.py:135–145`).

## Последствия

### Положительные

- Замена/отключение провайдера не затрагивает `worker.py` — меняется только
  `STT_PROVIDER` или фабрика.
- В тестах используется `StubProvider`, сеть не нужна.
- `FallbackProvider` даёт устойчивость: если SaluteSpeech отключён,
  обработка идёт через GigaAM.
- `STTUnavailable` не retryable: все варианты уже испробованы, повторять
  бессмысленно (см. `services/retry.py::is_retryable`).

### Отрицательные

- Двойная попытка в `FallbackProvider` увеличивает латентность при
  недоступности primary (ждём таймаут, затем secondary).
- `GigaAMProvider` по умолчанию ходит на `localhost:8001` — в Docker это
  означает, что GigaAM должен быть доступен из контейнера воркера; в
  `deploy/docker-compose.yml` отдельного сервиса GigaAM нет (нужен внешний
  адрес/переменная `GIGAAM_URL`).
- Класс `STTUnavailable` не хранит, какой именно провайдер упал; в логах
  видно только `stage=stt_failed error=STTUnavailable`.

### Нейтральные

- Поле `voice_messages.stt_provider` в модели есть, но воркер его не
  заполняет (`worker.py:152–154` сохраняет только `transcript`).

## Рассмотренные альтернативы

### Альтернатива A: Захардкодить один провайдер (только GigaAM)
- Плюсы: меньше кода.
- Минусы: нет резерва при недоступности; замена — правка воркера; тесты
  требуют моков httpx.
- Почему отклонена: доступность внешних STT-API нестабильна.

### Альтернатива B: Использовать готовую библиотеку (например, speech-recognition)
- Плюсы: готовые обёртки.
- Минусы: в основном синхронные; нет GigaAM/SaluteSpeech из коробки;
  добавляет зависимости.
- Почему отклонена: нужные провайдеры всё равно пришлось бы писать вручную.

### Альтернатива C: Ретраить `STTUnavailable` в ARQ
- Плюсы: шанс на восстановление при временной недоступности.
- Минусы: `FallbackProvider` уже попробовал оба провайдера; повтор увеличит
  задержку и дублирование запросов.
- Почему отклонена: ошибка классифицирована как не-retryable осознанно.

## Ссылки и связанные документы

- Код: [`services/stt.py`](../../services/stt.py), [`worker.py`](../../worker.py), [`config.py`](../../config.py), [`services/retry.py`](../../services/retry.py)
- Документация: Python — [abc.ABC](https://docs.python.org/3/library/abc.html); httpx — [AsyncClient](https://www.python-httpx.org/async/)
- Связанные ADR: [ADR-0003](0003-arq-vs-celery.md)
