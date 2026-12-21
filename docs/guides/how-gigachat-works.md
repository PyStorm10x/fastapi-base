# Как работает извлечение задачи через GigaChat

## TL;DR

`GigaChatClient` (`services/llm.py`) получает OAuth-токен по
`client_credentials` (Basic-авторизация `GIGACHAT_CREDENTIALS`), кэширует его
с учётом `expires_in` и вызывает `chat/completions` с
`response_format={"type": "json_schema"}` и `temperature=0`. Ответ
валидируется Pydantic-моделью `TaskExtraction`. Сетевые ошибки/5xx/429 и
невалидный JSON помечаются retryable и повторяются до 3 раз через
`services/retry.py::retry_async`; 401/403 — не повторяются.

## Проблема

Из свободной речи («Позвонить Ивану завтра в 15:00, уточнить сроки
поставки») нужно получить структуру: `title`, `description`, `due_at`
(ISO8601), `assignee`. Модель может ответить текстом с пояснениями,
невалидным JSON, выдумать дату или временно быть недоступной (5xx/429/сеть).
Нужен предсказуемый формат ответа и разумная политика повторов.

## Как устроено

### Шаг 1: OAuth-токен (`_get_token`, строки 114–149)

```
POST https://ngw.devices.sberbank.ru:9443/api/v2/oauth
Authorization: Basic <GIGACHAT_CREDENTIALS>
RqUID: 00000000-0000-0000-0000-000000000000
Content-Type: application/x-www-form-urlencoded

scope=GIGACHAT_SCOPE&grant_type=client_credentials
```

- `GIGACHAT_CREDENTIALS` — base64 от `client_id:client_secret` (получается в
  личном кабинете GigaChat).
- Токен кэшируется в `self._token`, время истечения — в
  `self._token_expires_at`. Повторный запрос к OAuth не делается, пока
  `time.time() < self._token_expires_at - 60` (запас 60 секунд).
- `expires_in` в ответе GigaChat приходит в миллисекундах: если значение
  `> 100000`, оно делится на 1000 (строки 144–148). По умолчанию 1800 с.
- Классификация ошибок OAuth:
  - `httpx.HTTPError` (сеть) → `LLMUnavailable` (retryable);
  - 401/403 → `LLMAuthError` (не retryable);
  - 5xx или 429 → `LLMUnavailable` (retryable);
  - прочие 4xx → `LLMError` (не retryable);
  - нет `access_token` в ответе → `LLMAuthError`.

### Шаг 2: запрос к модели (`extract_task`, строки 151–200)

Тело запроса:

```json
```json
{
  "model": "GigaChat-2-Max",
  "messages": [
    {"role": "system", "content": [{"text": "Ты извлекаешь данные по шаблону task."}]},
    {"role": "user", "content": [{"text": "<промпт + транскрипт>"}]}
  ],
  "model_options": {
    "temperature": 0,
    "response_format": {
      "type": "json_schema",
      "schema": {
        "type": "object",
        "properties": {
          "title": {"type": "string"},
          "description": {"anyOf": [{"type": "string"}, {"type": "null"}]},
          "due_at": {"anyOf": [{"type": "string"}, {"type": "null"}]},
          "assignee": {"anyOf": [{"type": "string"}, {"type": "null"}]}
        },
        "required": ["title"]
      },
      "strict": true
    }
  }
}
```

Endpoint — `https://api.giga.chat/v2/chat/completions` (`GIGACHAT_CHAT_URL`),
модель — `GIGACHAT_MODEL` (по умолчанию `GigaChat-2-Max`). На v1
(`gigachat.devices.sberbank.ru`) структурированный вывод не работает:
вложенный `json_schema.schema` возвращает 400, а плоский `schema`
игнорируется моделью.
```

Промпт `_build_prompt` (строки 81–90):

> Извлеки задачу из транскрипта. Относительные даты («завтра», «в пятницу»)
> вычисли от `<текущее время с таймзоной в ISO>`. Верни ISO8601 для `due_at`.
> Если `due_at` не удаётся извлечь — null, не выдумывай. Если задача не
> извлекается — верни `title="Не удалось распознать задачу"`.
> Транскрипт: `<transcript>`

`NOT_RECOGNIZED_TITLE = "Не удалось распознать задачу"` (строка 17).

### Шаг 3: разбор и валидация ответа

```python
data = response.json()
content = data["choices"][0]["message"]["content"]
if isinstance(content, str):
    content = json.loads(content)
return TaskExtraction.model_validate(content)
```

Любая из ошибок `KeyError`, `IndexError`, `ValueError` (`json.JSONDecodeError`),
`ValidationError` → `LLMInvalidResponse` (retryable) — строки 193–200.
Модель `TaskExtraction` (строки 44–48): `title: str`, остальные поля
необязательные (`None`).

### Шаг 4: retry и реакция воркера

- В воркере (`worker.py:160–172`) вызов обёрнут:
  `retry_async(lambda: llm.extract_task(transcript))`.
- `services/retry.py::retry_async`: до 3 попыток, backoff `2**attempt`
  секунд (1 с, затем 2 с), повторяет только если `is_retryable(exc)`.
- `is_retryable` (строки 15–32) считает retryable: `httpx.TimeoutException`,
  `httpx.ConnectError`, `httpx.ReadError`, `httpx.RemoteProtocolError`,
  любой `status_code == 429` или `>= 500`, а также исключения с атрибутом
  `retryable = True` (`LLMUnavailable`, `LLMInvalidResponse`).
- Если после всех попыток ошибка — статус `failed` в Redis, ответ
  `MSG_RETRY`, задача не создаётся.
- Если `title == NOT_RECOGNIZED_TITLE` — задача всё равно создаётся
  (с этим заголовком), но пользователю уходит `MSG_NOT_RECOGNIZED`
  (`worker.py:201–206`).

## Где в коде

| Файл | Что делает |
|---|---|
| `services/llm.py` | `LLMClient`, `GigaChatClient`, `StubLLMClient`, `TaskExtraction`, `LLMError`/`LLMAuthError`/`LLMUnavailable`/`LLMInvalidResponse`, `_build_prompt` |
| `services/retry.py` | `retry_async`, `is_retryable`, `MAX_ATTEMPTS = 3` |
| `worker.py` | вызов LLM, сохранение транскрипта до LLM, ответ пользователю, статус |
| `config.py` | `gigachat_credentials`, `gigachat_scope` |

## Частые ловушки

- **Ловушка 1:** неверный формат `GIGACHAT_CREDENTIALS`.
  - Почему: это base64 от `client_id:client_secret`, а не сам ключ.
  - Как избежать: скопировать значение «Authorization data» из кабинета
    GigaChat целиком.
- **Ловушка 2:** считать `expires_in` секундами всегда.
  - Почему: GigaChat может вернуть миллисекунды; код делит на 1000, если
    `> 100000`.
  - Как избежать: не трогать эту логику без проверки на реальном ответе.
- **Ловушка 3:** ждать, что `LLMAuthError` (401/403) повторится.
  - Почему: `retryable` не установлен, `is_retryable` вернёт `False`.
  - Как избежать: проверять `GIGACHAT_CREDENTIALS` и `GIGACHAT_SCOPE` при
    ошибке `stage=llm_failed error=LLMAuthError`.
- **Ловушка 4:** `RqUID` захардкожен.
  - Почему: в `services/llm.py:122` передаётся нулевой UUID, а не
    уникальный.
  - Как избежать: > TODO: уточнить у автора, менять ли на `uuid4()` (для
    MVP работает).
- **Ловушка 5:** LLM вернула `due_at` с датой в прошлом или неверную.
  - Почему: модель вычисляет относительные даты, ошибается.
  - Как избежать: поле необязательное; пользователь может исправить
    задачу через `PATCH /tasks/{id}`.

## Как отладить

- `pytest tests/test_stt_llm.py -k retry_classification` — классификация
  ошибок.
- `pytest tests/test_stt_llm.py -k llm_5xx_retries_then_fails` — 3 попытки и
  `failed`.
- `pytest tests/test_stt_llm.py -k llm_invalid_json_retries_then_succeeds` —
  повтор на `LLMInvalidResponse`.
- `docker compose -f deploy/docker-compose.yml --env-file deploy/.env logs arq-worker | grep -E 'stage=llm_(start|done|failed)'`.
- `psql ... -c "SELECT transcript FROM voice_messages ORDER BY id DESC LIMIT 3;"`
  — что распознал STT и ушло в LLM.

## Как расширить

- **Другая LLM** (например, локальная модель): реализовать `LLMClient`
  (`extract_task`), вернуть его из `startup` в `worker.py` вместо
  `GigaChatClient`.
- **Новые поля задачи** (например, приоритет): добавить поле в
  `TaskExtraction`, в JSON-схему запроса и в модель `Task` + миграция.
- **Другой промпт**: править `_build_prompt`; если нужны примеры (few-shot),
  добавлять сообщения в `messages`.

## Связанные документы

- [how-stt-works.md](how-stt-works.md) — откуда берётся транскрипт
- [how-arq-works.md](how-arq-works.md) — где вызывается LLM и как работает retry
- [../adr/0014-gigachat-json-schema.md](../adr/0014-gigachat-json-schema.md)
- [../adr/0006-stt-provider-abstraction.md](../adr/0006-stt-provider-abstraction.md)
- Внешняя документация: GigaChat API — `https://developers.sber.ru/docs/ru/gigachat/api/token`
  (OAuth) и `https://developers.sber.ru/docs/ru/gigachat/api/reference/rest/post-chat`
  (chat completions, `response_format`).
