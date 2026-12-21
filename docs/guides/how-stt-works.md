# Как работает распознавание речи (STT)

## TL;DR

Распознавание речи вынесено за интерфейс `STTProvider` (`services/stt.py`):
`StubProvider` (тесты), `GigaAMProvider` (HTTP `/transcribe`),
`SaluteSpeechProvider` (Sber API) и `FallbackProvider` (primary → secondary).
Провайдер выбирается по `STT_PROVIDER` в `get_stt_provider()`; при отказе
всех выбрасывается `STTUnavailable`, которое **не** повторяется
(`is_retryable` = `False`). Воркер получает провайдер из `ctx["stt_provider"]`.

## Проблема

Внешние STT-API нестабильны по доступности и условиям: SaluteSpeech
прекратил продажу новых пакетов физлицам и ограничил юрлиц; GigaAM может
быть развёрнут локально, но требует отдельного сервиса; в тестах нужен
детерминированный ответ без сети. Если зашить конкретный провайдер в
`worker.py`, замена/отключение потребуют правок бизнес-логики.

## Как устроено

### Шаг 1: интерфейс

```python
class STTProvider(ABC):
    @abstractmethod
    async def transcribe(self, file_bytes: bytes, mime: str) -> str: ...
```

`services/stt.py:18–21`. Метод асинхронный, возвращает текст транскрипта
или выбрасывает `STTUnavailable`.

### Шаг 2: реализации

| Класс | Как работает | Строки |
|---|---|---|
| `StubProvider` | возвращает `STUB_TRANSCRIPT = "Позвонить Ивану завтра в 15:00"` (или переданный текст) | 24–31 |
| `GigaAMProvider` | `POST {GIGAAM_URL}/transcribe` multipart `files={"file": ("audio", file_bytes, mime)}`, ответ `{"text": ...}`; `GIGAAM_URL` по умолчанию `http://localhost:8001` | 34–70 |
| `SaluteSpeechProvider` | `POST https://smartspeech.sber.ru/rest/v1/speech:recognize?language=ru-RU` с `Authorization: Bearer <SALUTE_API_KEY>`, тело — сырые байты аудио; текст из `text` или `" ".join(result)` | 73–115 |
| `FallbackProvider` | пробует `primary`, при любой ошибке — `secondary`; если оба упали → `STTUnavailable("All STT providers failed")` | 151–167 |

Если у `GigaAMProvider`/`SaluteSpeechProvider` нет `http_client` (в тестах),
они создают свой `httpx.AsyncClient(timeout=30.0)` на вызов. В воркере
передаётся общий клиент из `ctx["http_client"]`.

`SaluteSpeechProvider` без `SALUTE_API_KEY` сразу бросает
`STTUnavailable("SaluteSpeech API key is not configured")` (строки 87–88).

### Шаг 3: выбор провайдера (`get_stt_provider`, строки 126–148)

```mermaid
flowchart TD
    S{"STT_PROVIDER"} -->|stub| STUB["StubProvider"]
    S -->|gigaam| G["GigaAMProvider"]
    S -->|salutespeech| F1["FallbackProvider(SaluteSpeech, GigaAM)"]
    S -->|другое| W["warning → StubProvider"]
    G --> K{"SALUTE_API_KEY задан?"}
    K -->|да| F2["FallbackProvider(GigaAM, SaluteSpeech)"]
    K -->|нет| G2["только GigaAMProvider"]
```

Значение `settings.stt_provider` приводится к нижнему регистру; неизвестное
значение логируется warning и заменяется на `StubProvider`.

### Шаг 4: вызов в воркере

`worker.py:131–145`:

```python
try:
    transcript = await stt.transcribe(file_bytes, "audio/ogg")
except STTUnavailable as exc:
    logger.error("voice_message_id=%s stage=stt_failed error=%s", ...)
    await _set_voice_status(redis, voice.max_message_id, "failed")
    await _send_reply(max_client, bot_token, voice.chat_id, MSG_RETRY)
    return
```

- MIME захардкожен `"audio/ogg"`.
- `STTUnavailable` не retryable: `is_retryable` (`services/retry.py:15–32`)
  не считает его временной ошибкой, поэтому `retry_async` вокруг STT не
  используется — `FallbackProvider` уже попробовал все провайдеры.
- После успеха транскрипт сразу сохраняется в `voice_messages.transcript`
  (`worker.py:152–154`) до вызова LLM — чтобы не потерять при падении LLM.

## Где в коде

| Файл | Что делает |
|---|---|
| `services/stt.py` | `STTUnavailable`, `STTProvider`, `StubProvider`, `GigaAMProvider`, `SaluteSpeechProvider`, `FallbackProvider`, `get_stt_provider` |
| `worker.py` | `ctx["stt_provider"]`, вызов `transcribe`, обработка `STTUnavailable`, сохранение `transcript` |
| `config.py` | `stt_provider`, `salute_api_key` |
| `services/retry.py` | `is_retryable` (STTUnavailable → False) |
| `tests/test_stt_llm.py` | `test_stub_provider_and_llm_deterministic`, `test_fallback_provider_uses_secondary`, `test_process_voice_stt_failure_sends_error` |

## Частые ловушки

- **Ловушка 1:** ожидать, что `STT_PROVIDER=salutespeech` без
  `SALUTE_API_KEY` сработает.
  - Почему: `SaluteSpeechProvider` бросает `STTUnavailable`, затем
    `FallbackProvider` переходит на `GigaAMProvider`.
  - Как избежать: проверить `SALUTE_API_KEY`; для локальной проверки
    использовать `STT_PROVIDER=stub`.
- **Ловушка 2:** ждать, что GigaAM доступен в Docker «из коробки».
  - Почему: в `deploy/docker-compose.yml` нет сервиса GigaAM; `GigaAMProvider`
    ходит на `GIGAAM_URL` (по умолчанию `http://localhost:8001` — из
    контейнера это сам контейнер).
  - Как избежать: задать `GIGAAM_URL` на внешний/локальный адрес GigaAM
    или использовать `stub`.
- **Ловушка 3:** искать провайдера в `voice_messages.stt_provider`.
  - Почему: колонка есть в модели (`max_integration/models.py`), но
    воркер её не заполняет.
  - Как избежать: не полагаться на это поле; для диагностики используйте
    `stage=stt_start`/`stage=stt_done` в логах воркера.
- **Ловушка 4:** полагаться на формат ответа SaluteSpeech.
  - Почему: код принимает `data["text"]` или склеивает `data["result"]` —
    формат зависит от версии API.
  - Как избежать: при ошибках смотреть реальный ответ в логах/тестах.

## Как отладить

- `pytest tests/test_stt_llm.py -k fallback_provider_uses_secondary` —
  fallback работает.
- `pytest tests/test_stt_llm.py -k stt_failure_sends_error` — при
  `STTUnavailable` задача не создаётся, пользователю уходит `MSG_RETRY`.
- `pytest tests/test_stt_llm.py -k retry_classification` — `STTUnavailable`
  не retryable.
- `docker compose -f deploy/docker-compose.yml --env-file deploy/.env logs arq-worker | grep -E 'stage=stt_(start|done|failed)'`.
- `redis-cli get 'voice:<mid>'` — при ошибке будет `{"status": "failed", ...}`.

## Как расширить

- **Новый провайдер** (например, VK/Яндекс SpeechKit): создать класс
  наследника `STTProvider` с `async def transcribe`, добавить ветку в
  `_build_provider`/`get_stt_provider`, при необходимости — новую
  переменную в `config.py` и `.env.example`.
- **Новый порядок fallback**: добавить `FallbackProvider(primary, secondary)`
  в `get_stt_provider` (сейчас цепочка из двух).
- **Запись использованного провайдера**: сохранять в
  `voice_messages.stt_provider` в воркере (после успешного `transcribe`).
- **Новый MIME**: сейчас захардкожен `"audio/ogg"` (`worker.py`);
  можно брать из вложения MAX, если он передаёт тип.

## Связанные документы

- [how-gigachat-works.md](how-gigachat-works.md)
- [how-arq-works.md](how-arq-works.md)
- [../adr/0006-stt-provider-abstraction.md](../adr/0006-stt-provider-abstraction.md)
- [../api/webhooks.md](../api/webhooks.md)
- Внешняя документация: httpx — `https://www.python-httpx.org/async/`;
  Python `abc` — `https://docs.python.org/3/library/abc.html`.
