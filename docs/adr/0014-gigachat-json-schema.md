# ADR-0014: GigaChat с JSON-schema `response_format`

- **Статус:** Accepted
- **Дата:** 2026-12-17
- **Связанные:** [ADR-0006](0006-stt-provider-abstraction.md), [../guides/how-gigachat-works.md](../guides/how-gigachat-works.md), [../guides/how-arq-works.md](../guides/how-arq-works.md)

## Контекст

Из свободного транскрипта («Позвонить Ивану завтра в 15:00, уточнить сроки
поставки») нужно получить структуру задачи: `title`, `description`,
`due_at` (ISO8601), `assignee`. LLM может вернуть текст с пояснениями,
невалидный JSON или выдумать дату. Нужен предсказуемый формат ответа и
разумная обработка сбоев.

## Решение

`GigaChatClient` в `services/llm.py`:

- **OAuth**: `_get_token()` (строки 114–149) делает POST на
  `https://ngw.devices.sberbank.ru:9443/api/v2/oauth` с `Authorization: Basic
  <GIGACHAT_CREDENTIALS>`, `RqUID`, `scope=GIGACHAT_SCOPE`,
  `grant_type=client_credentials`; токен кэшируется с учётом `expires_in`
  (значение в миллисекундах переводится в секунды, если `> 100000`), с
  запасом 60 секунд до истечения;
- **формат ответа**: `POST https://api.giga.chat/v2/chat/completions`
  (настраивается `GIGACHAT_CHAT_URL`, модель — `GIGACHAT_MODEL`,
  по умолчанию `GigaChat-2-Max`) с `model_options.response_format =
  {"type": "json_schema", "schema": schema, "strict": true}` и
  `model_options.temperature = 0`. Важно: на v1 (`gigachat.devices.sberbank.ru`)
  вложенный `json_schema.schema` даёт `400 Empty schema with json format
  type is not supported`, а плоский `schema` модель игнорирует и отвечает
  произвольным текстом. В v2 сообщения передаются как `content: [{"text":
  "..."}]`, а ответ читается из `messages[0].content[0].text`
  (поддерживается и v1-формат `choices[0].message.content`);
- **`temperature: 0`** — детерминированный вывод;
- **промпт** `_build_prompt` передаёт текущее время для
  вычисления относительных дат («завтра», «в пятницу»), требует ISO8601 для
  `due_at`, запрещает выдумывать дату (`null`) и задаёт `title =
  NOT_RECOGNIZED_TITLE` («Не удалось распознать задачу»), если задача не
  извлекается;
- **валидация** результата через Pydantic `TaskExtraction.model_validate`
  (строка 198); ошибки парсинга/валидации → `LLMInvalidResponse`;
- **классификация ошибок**:
  - `LLMAuthError` (401/403) — не retryable;
  - `LLMUnavailable` (сеть, 5xx, 429) — `retryable = True`;
  - `LLMInvalidResponse` (невалидный JSON/схема) — `retryable = True`
    (модель иногда «шумит», повтор часто помогает);
  - прочие 4xx → `LLMError` (не retryable);
- в воркере вызов обёрнут в `retry_async(lambda: llm.extract_task(transcript))`
  (`worker.py:160–172`) — до 3 попыток, backoff `2**attempt`;
- если `extraction.title == NOT_RECOGNIZED_TITLE`, пользователю уходит
  `MSG_NOT_RECOGNIZED`, но задача всё равно создаётся (`worker.py:201–206`).

## Последствия

### Положительные

- Структурированный ответ: не нужно парсить свободный текст.
- `temperature=0` + `json_schema` снижают вариативность.
- Retry на `LLMInvalidResponse` и `LLMUnavailable` повышает успешность
  обработки без участия человека.
- Токен кэшируется — не ходим за OAuth на каждый запрос.

### Отрицательные

- Если GigaChat не поддерживает `json_schema` для конкретной модели/версии —
  запрос вернёт 4xx (`LLMError`, не retryable). Нужно проверить на
  актуальной версии API.
- `RqUID` захардкожен (`"00000000-0000-0000-0000-000000000000"`, строка 122) —
  формально должен быть уникальным UUID запроса; для MVP работает, но
  лучше генерировать `uuid4()`.
- Невалидный ответ LLM приводит к 3 попыткам с задержками 1 и 2 секунды —
  латентность растёт.
- `due_at` может быть вычислен неверно (LLM ошибается в относительных
  датах) — поле необязательное, пользователь может поправить.

### Нейтральные

- `tenacity` в `requirements.txt`, но retry — свой (`services/retry.py`),
  чтобы единообразно классифицировать ошибки для STT/LLM/MAX.

## Рассмотренные альтернативы

### Альтернатива A: Просить JSON в промпте без `response_format`
- Плюсы: работает на любой версии API.
- Минусы: модель добавляет текст вокруг JSON, нужен «выковыриватель» JSON,
  выше доля `LLMInvalidResponse`.
- Почему отклонена: `json_schema` даёт гарантию формата на стороне API.

### Альтернатива B: Regex/правила вместо LLM
- Плюсы: детерминированно, бесплатно, быстро.
- Минусы: плохо работает со свободной речью и относительными датами.
- Почему отклонена: задача именно про извлечение из естественного языка.

### Альтернатива C: `response_format={"type": "json_object"}` (без схемы)
- Плюсы: проще, поддерживается шире.
- Минусы: нет валидации полей на стороне API, модель может вернуть
  неожиданные ключи/типы.
- Почему отклонена: схема явно задаёт обязательные поля и типы.

### Альтернатива D: Не ретраить `LLMInvalidResponse`
- Плюсы: меньше запросов.
- Минусы: единичный «шум» модели приводит к неудаче обработки.
- Почему отклонена: повтор часто возвращает валидный ответ.

## Ссылки и связанные документы

- Код: [`services/llm.py`](../../services/llm.py), [`worker.py`](../../worker.py), [`config.py`](../../config.py), [`services/retry.py`](../../services/retry.py)
- Документация: GigaChat API — [OAuth / авторизация](https://developers.sber.ru/docs/ru/gigachat/api/token), [Chat completions](https://developers.sber.ru/docs/ru/gigachat/api/reference/rest/post-chat); httpx — [AsyncClient](https://www.python-httpx.org/async/)
- Связанные ADR: [ADR-0006](0006-stt-provider-abstraction.md), [ADR-0003](0003-arq-vs-celery.md)
