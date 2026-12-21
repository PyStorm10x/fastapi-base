# Безопасность

## TL;DR

Секреты хранятся только в `.env` (локально) и `deploy/.env` (production):
оба в `.gitignore`, права `600`. В репозиторий попадает только единый шаблон
`.env.example` с заглушками. `JWT_SECRET` — ≥32 случайных символа;
`FERNET_KEY` — валидный ключ Fernet, им шифруются `bot_token` и
`webhook_secret` в БД. Webhook защищён `X-Max-Bot-Api-Secret` (сравнение через
`hmac.compare_digest`). HTTPS — обязателен (существующий Traefik + Let's
Encrypt). Секреты и транскрипты не логируются. Известные ограничения:
`?token=<jwt>` в WS query, `404` по несуществующему `user_id` в webhook.

## Секреты в `.env`

| Переменная | Что это | Как проверить/сгенерировать |
|---|---|---|
| `JWT_SECRET` | секрет подписи JWT (HS256) | `python -c "import secrets; print(secrets.token_urlsafe(48))"`; в prod ≥32 случайных символов |
| `JWT_EXPIRE_MINUTES` | время жизни access-токена | по умолчанию `60` |
| `FERNET_KEY` | ключ шифрования `bot_token`/`webhook_secret` | `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"` |
| `GIGACHAT_CREDENTIALS` | base64 `client_id:client_secret` | из личного кабинета GigaChat (Authorization data) |
| `GIGACHAT_SCOPE` | scope GigaChat | `GIGACHAT_API_PERS` |
| `SALUTE_API_KEY` | ключ SaluteSpeech (опционально) | из кабинета SaluteSpeech |
| `POSTGRES_PASSWORD` | пароль Postgres в `deploy/docker-compose.yml` | надёжный пароль |
| `MAX_WEBHOOK_BASE_URL` | публичный HTTPS-адрес | `https://<DOMAIN>` |

Что где:

- `.env` — локальные значения, **не коммитится** (в `.gitignore` есть `.env`,
  `.env/`, `env/`, `.venv/`).
- `deploy/.env` — production-значения, **не коммитится** (в `.gitignore`).
- `.env.example` — единый шаблон с заглушками (локальный запуск + production:
  `DOMAIN`, `TRAEFIK_*`, `POSTGRES_*`, секреты), коммитится.
- `.gitignore` также исключает `acme.json`, `postgres_data/`,
  `redis_data/`, `.pytest_cache/`, `.ruff_cache/`, `deploy/.env`, `sentinel/`.
- Права: `chmod 600 .env`, `chmod 600 deploy/.env`. `acme.json` принадлежит
  существующему Traefik и настраивается на стороне сервера.

Проверка, что `.env` не попал в git:

```bash
git check-ignore -v .env deploy/.env
git ls-files | grep -E '(^|/)\.env$'   # не должно ничего вывести
```

## Валидация `FERNET_KEY` при старте

`config.py`: `@field_validator("fernet_key")` пытается создать
`Fernet(value.encode())`; при ошибке приложение не стартует с подсказкой, как
сгенерировать ключ. Это защищает от запуска с невалидным ключом.

## Шифрование токенов в БД

- `services/crypto.py`: `encrypt(value)` / `decrypt(token)` через Fernet
  (`_fernet()` создаёт `Fernet(settings.fernet_key.encode())` при каждом
  вызове — чтобы тесты могли подменить ключ).
- `settings_app/services.py::save_bot_settings` сохраняет
  `bot_token_encrypted` и `webhook_secret_encrypted`.
- API не возвращает секреты: `GET /settings/max` отдаёт только `max_bot_id`,
  `is_active`, `has_token` (`settings_app/router.py`).
- См. [ADR-0007](../adr/0007-fernet-encryption.md).

## Webhook: `X-Max-Bot-Api-Secret`

`max_integration/webhook.py::verify_max_secret`:

1. нет бота → 404; бот неактивен → 403;
2. нет заголовка `X-Max-Bot-Api-Secret` → 403 `Missing secret`;
3. `expected = decrypt(bot.webhook_secret_encrypted)`; ошибка расшифровки →
   403 `Invalid secret`;
4. `hmac.compare_digest(header, expected)` — сравнение за постоянное время
   (защита от timing-атак); несовпадение → 403 `Invalid secret`.

## HTTPS

- MAX требует публичный HTTPS-эндпоинт для webhook (README «Ограничения»).
- TLS терминируется существующим Traefik на сервере: наш `api` подключён к
  внешней сети `${TRAEFIK_NETWORK:-web}` и размечен метками
  `traefik.http.routers.voice-task.*` в `deploy/docker-compose.yml`
  (`entrypoints=${TRAEFIK_ENTRYPOINT:-websecure}`,
  `certresolver=${TRAEFIK_CERTRESOLVER:-letsencrypt}`).
- Сертификаты хранит существующий Traefik (`acme.json` на стороне сервера).
- Проверка: `curl -fsS https://<DOMAIN>/health`,
  `docker logs <traefik-container> 2>&1 | grep -i "certificate obtained"`.

## Что НЕ логируется

- `bot_token`, `webhook_secret`, `JWT_SECRET`, `FERNET_KEY`,
  `GIGACHAT_CREDENTIALS`, `SALUTE_API_KEY`;
- транскрипты (`voice_messages.transcript`) и содержимое аудио;
- в логах только `type(exc).__name__`, `stage`, `voice_message_id`, `task_id`,
  `request_id`.

Проверяется тестом `test_secrets_not_logged` (`tests/test_stt_llm.py`):
после `process_voice` в логах нет `bot-token`, `hook-secret` и
`STUB_TRANSCRIPT`.

## Ротация ключей

### Компрометация `JWT_SECRET`

- Все выпущенные JWT станут невалидными сразу после смены секрета.
- Действия: сгенерировать новый `JWT_SECRET`, обновить `.env` (или
  `deploy/.env` на сервере), перезапустить `api` и `arq-worker`:
  `docker compose -f deploy/docker-compose.yml --env-file deploy/.env up -d --force-recreate api arq-worker`.
  Пользователи заново логинятся через `/auth/login`.
- Отзыва токенов «по одному» нет (нет blacklist) — смена секрета
  инвалидирует все.

### Компрометация `FERNET_KEY`

- Старые `bot_token_encrypted`/`webhook_secret_encrypted` невозможно будет
  расшифровать новым ключом.
- Действия:
  1. Зафиксировать, что ключ скомпрометирован, и сгенерировать новый.
  2. Нужна перешифровка всех `max_bots`. Готового скрипта перешифровки в коде
     нет; вариант — расшифровать старым ключом и зашифровать новым в разовой
     операции (`MultiFernet` позволил бы читать старым и писать новым без
     изменения схемы).
  3. Практический путь для MVP: попросить пользователей заново ввести
     `bot_token`/`webhook_secret` через `PUT /settings/max` (запись
     перезапишется с новым ключом) и обновить `FERNET_KEY` в `.env`.
- Внимание: при смене ключа без перешифровки webhook начнёт отвечать 403
  `Invalid secret` (ошибка расшифровки), а воркер — не сможет расшифровать
  `bot_token`.

### Компрометация `GIGACHAT_CREDENTIALS` / `SALUTE_API_KEY`

- Перевыпустить ключ в личном кабинете провайдера, обновить `.env` (или
  `deploy/.env` на сервере), перезапустить `arq-worker` (и `api`, т.к.
  `settings` читается в обоих).

## Ограничения (осознанные trade-offs из README)

- **WebSocket: `?token=<jwt>` в query-параметре** — токен может попасть в
  access-логи прокси/сервера, историю браузера. Для продакшена рекомендуется
  cookie или заголовок `Authorization`. См.
  [ADR-0009](../adr/0009-websocket-auth-query-param.md).
- **Webhook: `404` при несуществующем `user_id`** — раскрывает, существует ли
  пользователь с таким id. Осознанный trade-off для MVP; альтернатива
  (поиск бота по секрету) сложнее и медленнее.
- **Портал хранит JWT в `localStorage`** (`templates/tasks.html`) — уязвимо
  к XSS; текущий UI минимальный, внешних скриптов (кроме HTMX с CDN) нет.
- **Нет отзыва JWT до истечения** — токен живёт `JWT_EXPIRE_MINUTES`.

## Связанные документы

- [deployment.md](deployment.md) — деплой и HTTPS
- [troubleshooting.md](troubleshooting.md) — 403/401 и сертификаты
- [backup.md](backup.md) — бэкап (в т.ч. что без `FERNET_KEY` бесполезно)
- [../adr/0007-fernet-encryption.md](../adr/0007-fernet-encryption.md)
- [../adr/0009-websocket-auth-query-param.md](../adr/0009-websocket-auth-query-param.md)
- [../adr/0005-multitenancy-one-bot-per-user.md](../adr/0005-multitenancy-one-bot-per-user.md)
- [../guides/how-max-bot-works.md](../guides/how-max-bot-works.md)
- [../api/auth.md](../api/auth.md)
- [../api/settings.md](../api/settings.md)
- Внешняя документация: OWASP — `https://cheatsheetseries.owasp.org/`;
  cryptography Fernet — `https://cryptography.io/en/latest/fernet/`.
