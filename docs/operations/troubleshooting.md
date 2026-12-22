# Troubleshooting: типовые проблемы

## TL;DR

Таблица «симптом → причина → решение» для самых частых проблем: старт без
Redis, 503 на webhook, 401/403/404, ошибки MAX API, STT/LLM, Alembic и
PostgreSQL, Traefik и сертификаты, Docker Compose, тесты. Каждая строка
ссылается на код или другой документ.

## Таблица

| # | Симптом | Причина | Решение |
|---|---|---|---|
| 1 | Старт приложения ~10–11 секунд, в логах `ARQ pool is unavailable at startup` | Redis не запущен/недоступен; `create_pool` ретраит подключение, затем `app.state.arq_pool = None` (`main.py:39–45`) | Это норма в dev без Redis. Запустите Redis (`docker run -d -p 6379:6379 redis:7-alpine`) и перезапустите `uvicorn`. В проде — проверьте `REDIS_URL` и контейнер `redis` |
| 2 | Webhook отвечает `503 {"detail": "Queue unavailable"}`, в логах `stage=error arq_unavailable` | `app.state.arq_pool is None` (`max_integration/webhook.py:188–198`) | Проверить Redis (`redis-cli ping`), `REDIS_URL`, перезапустить `api`. MAX повторит доставку позже (идемпотентность защитит от дублей) |
| 3 | `401 {"detail": "Could not validate credentials"}` на `/auth/me`, `/tasks`, `/settings` | Нет заголовка `Authorization`, битый или истёкший JWT (`users_app/dependencies.py:21–38`) | Заново `POST /auth/login`, проверить `JWT_EXPIRE_MINUTES`, формат `Authorization: Bearer <token>` |
| 4 | `401 {"detail": "Incorrect email or password"}` на `/auth/login` | Неверный email/пароль или неверный content-type (нужен form-data, поле `username`) | Проверить `username` = email; отправлять `-d "username=...&password=..."`, а не JSON |
| 5 | Webhook отвечает `403 {"detail": "Missing secret"}` | Нет заголовка `X-Max-Bot-Api-Secret` (`verify_max_secret`, строки 42–45) | MAX должен передавать секрет из `set_webhook`; при ручном curl — добавить заголовок |
| 6 | Webhook отвечает `403 {"detail": "Invalid secret"}` | Секрет не совпадает с сохранённым или не расшифровывается (например, сменили `FERNET_KEY`) | Проверить `webhook_secret` (5–256 символов `[A-Za-z0-9_-]`); при смене `FERNET_KEY` пересохранить настройки через `PUT /settings/max` |
| 7 | Webhook отвечает `403 {"detail": "Bot is inactive"}` | `max_bots.is_active = False` (`webhook.py:38–41`) | Повторный `PUT /settings/max` ставит `is_active=True` |
| 8 | Webhook отвечает `404 {"detail": "Bot not found"}` | Нет строки `max_bots` для `user_id` из URL (`webhook.py:33–37`) | Настроить бота через `PUT /settings/max`; проверить, что URL содержит правильный `user_id` |
| 9 | Webhook отвечает `400 {"detail": "Invalid JSON"}` / `missing message mid` / `missing attachment file id` | Тело не JSON, нет `message.body.mid` или `attachments[].payload.token/url` | Проверить формат update (см. [../api/webhooks.md](../api/webhooks.md)) |
| 10 | Webhook отвечает `200 {"ok": true}`, но задача не создаётся | Игнор: не `message_created`, нет аудио, файл > 10 МБ, дубликат с существующей задачей (`stage=ignored reason=...`) | Смотреть `docker compose -f deploy/docker-compose.yml --env-file deploy/.env logs api \| grep 'stage=ignored'`; причина в `reason=` |
| 11 | Голосовое принято (200), но задача не появляется, в логах воркера тишина | ARQ-воркер не запущен или не видит Redis/БД | `docker compose -f deploy/docker-compose.yml --env-file deploy/.env ps arq-worker`; локально — запустить `arq worker.WorkerSettings` |
| 12 | `PUT /settings/max` отвечает `400 {"detail": "Bot token rejected by MAX"}` | MAX отклонил `bot_token` (`MaxAuthError`, 401/403 от MAX) | Проверить токен: `curl -H "Authorization: <токен>" https://platform-api2.max.ru/me`; токен берётся на `https://business.max.ru/self` → «Чат-боты» → «⋮» → «Настройки»; `MaxClient` шлёт его только в заголовке `Authorization` |
| 13 | `PUT /settings/max` отвечает `503 {"detail": "MAX API is unavailable"}`, в логах `CERTIFICATE_VERIFY_FAILED` | MAX API недоступен или TLS не доверяет сертификату `platform-api2.max.ru` (он выпущен НУЦ Минцифры) | Проверить сеть/VPS и `MAX_API_BASE_URL=https://platform-api2.max.ru`; убедиться, что файл из `MAX_CA_BUNDLE` (`certs/russian_trusted_root_ca.pem`) есть в образе |
| 14 | `PUT /settings/max` отвечает `502 {"detail": "MAX API error"}` | Прочая ошибка MAX API (4xx) или `200 {"success": false, ...}` (например, неверный webhook `secret` или недоступный URL) | Проверить формат `webhook_secret` (5–256 символов `[A-Za-z0-9_-]`), HTTPS на порту 443 и логи `max_integration` |
| 15 | В логах воркера `stage=stt_failed error=STTUnavailable` | Все STT-провайдеры недоступны или не настроены (`services/stt.py`) | Для `salutespeech` — проверить `SALUTE_API_KEY` (провайдер может быть отключён для физлиц); для `gigaam` — проверить `GIGAAM_URL`/доступность сервиса; для dev — `STT_PROVIDER=stub` |
| 16 | В логах `stage=llm_failed error=LLMAuthError` | Неверные `GIGACHAT_CREDENTIALS`/`GIGACHAT_SCOPE` (401/403 от GigaChat) | Проверить base64 `client_id:client_secret` и scope; перезапустить воркер |
| 17 | В логах `stage=llm_failed error=LLMUnavailable` после 3 попыток | GigaChat недоступен (сеть/5xx/429) | Повторить позже; проверить доступность GigaChat с VPS; см. [../guides/how-gigachat-works.md](../guides/how-gigachat-works.md) |
| 18 | В логах `stage=download_failed` | MAX не отдал медиа по `payload.url` (ссылка истекла, файл удалён, сеть) | Проверить `bot_token` (расшифровку — см. п. 6), доступность `platform-api2.max.ru` и CDN MAX; `file_url` сохраняется из `payload.url` в `voice_messages`; пользователь получит `MSG_RETRY` |
| 19 | `alembic upgrade head` падает на PostgreSQL, но работает на SQLite | Диалект-специфичная миграция/ограничение; для изменений в SQLite нужен `batch_alter_table` (`f6b2c5d4e9a3_...py:31`) | Смотреть текст ошибки; прогонять миграции на PostgreSQL (`TEST_DB_URL`) перед деплоем; см. [../adr/0010-postgresql-vs-sqlite.md](../adr/0010-postgresql-vs-sqlite.md) |
| 20 | `pytest` падает на PostgreSQL, но зелёный на SQLite | Диалект-специфичное поведение (FK, UNIQUE, `TRUNCATE ... CASCADE`, `batch_alter_table`) | Запустить `TEST_DB_URL=postgresql+asyncpg://... pytest tests -v`; воспроизвести и исправить код/миграцию |
| 21 | Приложение не стартует: `FERNET_KEY is not a valid Fernet key` | Невалидный `FERNET_KEY` (`config.py`) | Сгенерировать ключ: `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"` и вписать в `.env` или `deploy/.env` |
| 22 | Существующий Traefik не выдаёт сертификат / домен не открывается | DNS не указывает на VPS; порты 80/443 закрыты; `acme.json` не `600`; неверный `DOMAIN` в `deploy/.env` или настройки Traefik | Проверить `dig +short <DOMAIN>`, firewall/security group, `chmod 600 acme.json` на стороне Traefik, `docker logs <traefik-container> \| grep -i certificate` |
| 23 | `docker compose config` / `up` падает с ошибкой синтаксиса или пустыми переменными | Опечатка в YAML или отсутствуют `DOMAIN`/`TRAEFIK_*`/`POSTGRES_*` в `deploy/.env` | `docker compose -f deploy/docker-compose.yml --env-file deploy/.env config` покажет подстановку; проверить `deploy/.env` |
| 24 | Traefik не видит контейнеры / отдаёт 404 для домена | `api` не подключён к сети Traefik или неверный `TRAEFIK_NETWORK`/`DOMAIN` | Проверить `docker network inspect web`, `TRAEFIK_NETWORK` в `deploy/.env`, метки `traefik.*` у `api`, `docker logs <traefik-container>` |
| 25 | Задачи создаются, но не обновляются в портале «мгновенно» | Pub/Sub не гарантирует доставку; событие потеряно (`ADR-0004`) или портал не переподключил WebSocket | Портал переподключается автоматически (`static/js/portal.js`) и перезагружает данные по событиям/при открытии вкладки; проверить `/ws/tasks` в DevTools; для гарантий — Redis Streams/outbox (future work) |
| 26 | `sqlalchemy.exc.MissingGreenlet` | Смешаны sync и async вызовы ORM/ленивые загрузки | Использовать только async-сессию и `select`; проверить, что `expire_on_commit=False` |
| 27 | Дубли задач из одного голосового | Ручной перезапуск джоба `process_voice` после физического удаления задачи или обход UNIQUE `voice_message_id` | Задачи удаляются физически ([ADR-0015](../adr/0015-soft-delete-tasks.md)); `voice_messages.max_message_id` UNIQUE и `max_tries=1` защищают от повторной доставки webhook. Проверить ограничения: `SELECT voice_message_id, count(*) FROM tasks WHERE voice_message_id IS NOT NULL GROUP BY 1 HAVING count(*) > 1;` |
| 28 | Логи не в JSON (текстовые строки) | Это `uvicorn.access` или `setup_logging()` не вызван | `setup_logging()` вызывается в `lifespan` и `worker.startup`; `uvicorn.access` всегда в своём формате (`services/logging.py:44–47`) |
| 29 | `ssl.SSLCertVerificationError: CERTIFICATE_VERIFY_FAILED` / `unable to get local issuer certificate` при запросе к MAX | Сертификат `platform-api2.max.ru` выпущен НУЦ Минцифры, которого нет в certifi | Проверить `MAX_CA_BUNDLE=certs/russian_trusted_root_ca.pem` (файл должен быть в образе); контекст собирает `services/tls.py::build_ssl_context` |
| 30 | `/portal/enter` показывает «Ссылка устарела» или «Слишком много попыток входа» | `POST /auth/portal-link` вернул `401` (просроченный `portal_link`-токен, TTL `PORTAL_LINK_EXPIRE_MINUTES`) или `429` (лимит 60/мин на IP клиента). За Traefik IP берётся из `X-Real-Ip`/`X-Forwarded-For` (`main.py::_client_ip`) | Запросите новую ссылку: `/start` в боте → «Открыть портал». Если `429` повторяется — проверьте, что Traefik проставляет `X-Real-Ip`/`X-Forwarded-For`; для отладки лимитов — `redis-cli keys 'rl:portal_link:*'` |

## Диагностика в одну команду

```bash
COMPOSE="docker compose -f deploy/docker-compose.yml --env-file deploy/.env"

# Здоровье всего стека
$COMPOSE ps && curl -fsS https://<DOMAIN>/health

# Ошибки за последнее время
$COMPOSE logs --tail=200 api arq-worker | grep -E '"level":"(ERROR|WARNING)"'

# Webhook-события
$COMPOSE logs api | grep -E 'stage=(received|ignored|enqueued|error)'

# Статусы голосовых
$COMPOSE exec redis redis-cli keys 'voice:*'
```

## Связанные документы

- [deployment.md](deployment.md) — деплой
- [monitoring.md](monitoring.md) — что смотреть в логах
- [security.md](security.md) — секреты и ключи
- [../guides/how-max-bot-works.md](../guides/how-max-bot-works.md)
- [../guides/how-arq-works.md](../guides/how-arq-works.md)
- [../guides/how-gigachat-works.md](../guides/how-gigachat-works.md)
- [../guides/how-stt-works.md](../guides/how-stt-works.md)
- [../adr/0013-503-on-arq-pool-none.md](../adr/0013-503-on-arq-pool-none.md)
- [../adr/0010-postgresql-vs-sqlite.md](../adr/0010-postgresql-vs-sqlite.md)
- [../adr/0004-redis-single-instance.md](../adr/0004-redis-single-instance.md)
