# ADR-0007: Fernet-шифрование токенов бота

- **Статус:** Accepted
- **Дата:** 2026-12-17
- **Связанные:** [ADR-0005](0005-multitenancy-one-bot-per-user.md), [../operations/security.md](../operations/security.md), [../api/settings.md](../api/settings.md)

## Контекст

Пользователь портала вводит `bot_token` и `webhook_secret` своего MAX-бота.
Эти значения дают полный контроль над ботом (читать сообщения, отправлять
ответы). Хранить их в БД в открытом виде нельзя: дамп PostgreSQL или
SQL-инъекция раскроют боты всех пользователей. При этом значения должны
быть доступны приложению для вызовов MAX API (расшифровка на лету).

## Решение

Симметричное шифрование **Fernet** (AES-128-CBC + HMAC-SHA256 из
`cryptography`) с ключом из переменной `FERNET_KEY`:

- `services/crypto.py`: `_fernet()` создаёт `Fernet(settings.fernet_key.encode())`
  при каждом вызове (чтобы тесты могли подменить ключ фикстурой),
  `encrypt(value)` / `decrypt(token)` — обёртки;
- в `settings_app/services.py::save_bot_settings` (`строки 35–50`)
  `bot_token_encrypted=encrypt(bot_token)`,
  `webhook_secret_encrypted=encrypt(webhook_secret)`;
- в `max_integration/webhook.py::verify_max_secret` секрет расшифровывается
  и сравнивается с заголовком через `hmac.compare_digest` (строки 46–55);
- в `worker.py:104` токен расшифровывается для скачивания файла и ответа;
- `config.py:37–48` валидирует `FERNET_KEY` при старте: невалидный ключ
  роняет приложение с подсказкой, как сгенерировать ключ;
- API не возвращает секреты: `GET /settings/max` отдаёт только
  `has_token` (`settings_app/router.py:39–43`).

## Последствия

### Положительные

- Дамп БД без `FERNET_KEY` бесполезен для атакующего.
- Ошибка «забыли зашифровать» ловится валидатором ключа и тестом
  `test_crypto_roundtrip` (`tests/test_settings.py:199`).
- `hmac.compare_digest` защищает сравнение секрета от timing-атак.
- В логах секреты не появляются (тест `test_secrets_not_logged`,
  `tests/test_stt_llm.py:232`).

### Отрицательные

- Компрометация `FERNET_KEY` (и дампа) раскрывает все токены — ключ нужно
  хранить в секретах, а не в репозитории.
- Смена ключа требует перешифровки всех `max_bots` (см.
  [../operations/security.md](../operations/security.md)).
- Расшифровка — на каждый вызов MAX API (мелкие накладные расходы, не
  критично).

### Нейтральные

- Fernet не даёт ротации ключей «из коробки»; `MultiFernet` можно ввести
  позже без изменения схемы (поле хранит одну строку токена).

## Рассмотренные альтернативы

### Альтернатива A: Хранить в открытом виде
- Плюсы: просто, нет зависимости от ключа.
- Минусы: утечка БД = утечка всех ботов.
- Почему отклонена: недопустимо для токенов сторонних сервисов.

### Альтернатива B: Хэшировать (bcrypt/argon2)
- Плюсы: необратимость.
- Минусы: токен нужно передавать в MAX API в открытом виде — хэш не подходит.
- Почему отклонена: нужно обратимое шифрование, а не хэш.

### Альтернатива C: Секреты в переменных окружения / Vault
- Плюсы: ключ вне БД.
- Минусы: пользовательские токены динамические (вводятся в UI), Vault —
  лишняя инфраструктура для MVP.
- Почему отклонена: для MVP достаточно `FERNET_KEY` в `.env`.

### Альтернатива D: KMS облачного провайдера
- Плюсы: управляемая ротация.
- Минусы: зависимость от облака, стоимость, задержки.
- Почему отклонена: проект рассчитан на самостоятельный VPS.

## Ссылки и связанные документы

- Код: [`services/crypto.py`](../../services/crypto.py), [`settings_app/services.py`](../../settings_app/services.py), [`max_integration/webhook.py`](../../max_integration/webhook.py), [`worker.py`](../../worker.py), [`config.py`](../../config.py)
- Документация: cryptography — [Fernet (symmetric encryption)](https://cryptography.io/en/latest/fernet/); Python — [hmac.compare_digest](https://docs.python.org/3/library/hmac.html#hmac.compare_digest)
- Связанные ADR: [ADR-0005](0005-multitenancy-one-bot-per-user.md)
