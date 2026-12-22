# Чек-лист деплоя на VPS

## TL;DR

Пошаговый чек-лист выката проекта «Голос → задача» на Linux VPS с уже
работающим Traefik (аналогично примеру `sentinel/`): DNS → сеть `web` →
`deploy/.env` → GitHub Secrets → push в `main` (или `bash deploy/deploy.sh`)
→ проверка `/health` и сертификата → регистрация в портале → настройка
MAX-бота → голосовое → задача → идемпотентность и изоляция → логи.
Подробные объяснения — в [operations/deployment.md](operations/deployment.md).

## 1. Подготовка

- [ ] Linux VPS (Ubuntu/Debian) с Docker Engine и Docker Compose v2.
- [ ] На сервере уже работает Traefik (entrypoint `websecure`, certresolver
      `letsencrypt`) и он подключён к docker-сети `web` (проверка:
      `docker network inspect web`). Если сеть называется иначе — задайте
      `TRAEFIK_NETWORK` в `deploy/.env`.
- [ ] Порты **80** и **443** открыты и заняты существующим Traefik.
- [ ] Домен и A-запись (и при необходимости `www`) указывают на IP VPS.
      Проверка: `dig +short <DOMAIN>` → IP сервера.
- [ ] Получены `GIGACHAT_CREDENTIALS` (base64 `client_id:client_secret`) и
      при необходимости `SALUTE_API_KEY`.

## 2. Репозиторий и `deploy/.env`

- [ ] `git clone <repo-url> /opt/voice-task && cd /opt/voice-task`.
- [ ] `cp .env.example deploy/.env`.
- [ ] В `deploy/.env` заполнено:
  - [ ] `DOCKER_USERNAME` (совпадает с GitHub secret `DOCKER_USERNAME`).
  - [ ] `DOMAIN`, `TRAEFIK_NETWORK` (`web`), `TRAEFIK_ENTRYPOINT`
        (`websecure`), `TRAEFIK_CERTRESOLVER` (`letsencrypt`).
  - [ ] `JWT_SECRET` — случайная строка ≥ 32 символов
        (`python3 -c "import secrets; print(secrets.token_urlsafe(48))"`).
  - [ ] `FERNET_KEY` — валидный ключ Fernet
        (`python3 -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`).
  - [ ] `GIGACHAT_CREDENTIALS`, `GIGACHAT_SCOPE`.
  - [ ] `STT_PROVIDER` (`gigaam` / `salutespeech` / `stub`), `SALUTE_API_KEY`
        (опционально).
  - [ ] `MAX_API_BASE_URL=https://platform-api2.max.ru`.
  - [ ] `MAX_WEBHOOK_BASE_URL=https://<DOMAIN>`.
  - [ ] `MAX_CA_BUNDLE=certs/russian_trusted_root_ca.pem`.
  - [ ] `MAX_BOT_TOKEN` (токен общего бота) и `MAX_WEBHOOK_SECRET`
        (5–256 символов `[A-Za-z0-9_-]`) — для общего бота; оставьте пустыми,
        если нужен только режим `PUT /settings/max` (см. раздел 6).
  - [ ] `POSTGRES_USER`, `POSTGRES_PASSWORD` (надёжный), `POSTGRES_DB`.
- [ ] `chmod 600 deploy/.env`.
- [ ] `.env` не в git: `git check-ignore -v deploy/.env` показывает `.env`.

## 3. GitHub Secrets

- [ ] `DOCKER_USERNAME`, `DOCKER_PASSWORD` — Docker Hub (логин + access token).
- [ ] `HOST`, `USER`, `SSH_KEY` — SSH-доступ к серверу.
- [ ] `TELEGRAM_TO`, `TELEGRAM_TOKEN` — уведомления о деплое.

## 4. Запуск

- [ ] `docker compose -f deploy/docker-compose.yml --env-file deploy/.env config`
      — без ошибок, переменные подставляются.
- [ ] Автоматически: push в `main` (GitHub Actions: тесты → build → push в
      Docker Hub → SSH-деплой `pull` + `up -d --no-build`).
- [ ] Или вручную на сервере: `bash deploy/deploy.sh`.
- [ ] `docker compose -f deploy/docker-compose.yml --env-file deploy/.env ps` —
      `postgres`, `redis` healthy; `api`, `arq-worker` Up.
- [ ] `docker compose -f deploy/docker-compose.yml --env-file deploy/.env logs api | tail -50`
      — нет `ARQ pool is unavailable at startup`.

## 5. Проверка после старта

- [ ] `curl -fsS https://<DOMAIN>/health` → `{"status":"ok"}`.
- [ ] `docker logs <traefik-container> 2>&1 | grep -i "certificate obtained"` —
      сертификат получен (ошибки — см.
      [operations/troubleshooting.md](operations/troubleshooting.md)).
- [ ] `https://<DOMAIN>/register` открывается, регистрация проходит.
- [ ] Вход через `/login` → открывается `/portal` (вкладки «Обзор», «Задачи», «Канбан», «Финансы», «Настройки»).
- [ ] `GET /settings/max` с Bearer-токеном отвечает
      `{"max_bot_id": null, "is_active": false, "has_token": false}` (бот
      ещё не настроен).

## 6. Настройка MAX-бота

### Общий бот (рекомендуется)

- [ ] `MAX_BOT_TOKEN` и `MAX_WEBHOOK_SECRET` заданы в `deploy/.env`,
      `MAX_WEBHOOK_BASE_URL=https://<DOMAIN>`.
- [ ] В логах api при старте нет `Не удалось зарегистрировать webhook` /
      `Не удалось установить меню команд`.
- [ ] В MAX бот открывается, в меню есть `/start`, `/portal`, `/tasks`,
      `/about`, `/reset_password`, `/delete`, `/stimul`, `/advice`, `/help`;
      кнопки «Задачи» и «О проекте» работают.
- [ ] `/start` создаёт аккаунт, присылает логин, пароль и кнопку «Открыть
      портал»; кнопка открывает `/portal/enter` и сразу пускает в
      `/portal`.
- [ ] `/delete` → «Да, удалить» удаляет аккаунт; повторный `/start` создаёт
      новый.

### Свой бот у пользователя (альтернатива)

- [ ] Токен получен на `https://business.max.ru/self` → «Чат-боты» →
      «⋮» → «Настройки» (нужен верифицированный профиль резидента РФ).
      Проверка: `curl -H "Authorization: <токен>" https://platform-api2.max.ru/me`
      возвращает JSON с `user_id` бота.
- [ ] `PUT /settings/max` с `bot_token` и `webhook_secret` (5–256 символов
      `[A-Za-z0-9_-]`) → `{"ok": true}`.
- [ ] `GET /settings/max` → `"is_active": true`, `"has_token": true`;
      токен и секрет в ответе не видны.
- [ ] В MAX у бота зарегистрирован webhook
      `https://<DOMAIN>/webhooks/max/<user_id>` (сделано автоматически
      `set_webhook`).
- [ ] Проверка негативного сценария: `POST /webhooks/max/<user_id>` без
      заголовка `X-Max-Bot-Api-Secret` → `403 Missing secret`; с неверным
      секретом → `403 Invalid secret`; для несуществующего `user_id` →
      `404 Bot not found`.

## 7. Голосовое → задача

- [ ] Отправить боту в MAX голосовое («Позвонить Ивану завтра в 15:00»).
- [ ] Бот ответил в MAX «Задача создана: …».
- [ ] Задача появилась в портале `/portal` (или в `GET /tasks`).
- [ ] В логах воркера видны стадии `stage=stt_done`, `stage=llm_done`,
      `stage=reply_sent` (с одним `request_id`).
- [ ] `docker compose -f deploy/docker-compose.yml --env-file deploy/.env exec redis redis-cli get 'voice:<max_message_id>'`
      → `{"status": "done", "task_id": ...}` (если Redis доступен).

## 8. Идемпотентность

- [ ] Повторно отправить то же webhook-событие (или попросить MAX повторить
      доставку) — вторая задача не создаётся; в логах
      `stage=ignored reason=duplicate` (если задача уже есть) либо
      `voice_messages` остаётся одна.
- [ ] В БД нет дублей:
      `SELECT voice_message_id, count(*) FROM tasks WHERE voice_message_id IS NOT NULL GROUP BY 1 HAVING count(*) > 1;`
      → пусто.

## 9. Изоляция пользователей

- [ ] Зарегистрировать второго пользователя (B) и создать у него задачу.
- [ ] Под пользователем A: `GET /tasks` не показывает задачу B;
      `GET /tasks/<id_B>` → `404`.
- [ ] `PATCH`/`DELETE` чужой задачи → `404`.

## 10. Логи и мониторинг

- [ ] Логи приложения — JSON (`timestamp`, `level`, `logger`, `event`,
      `request_id`).
- [ ] Поиск по `request_id` находит всю цепочку в `api` и `arq-worker`.
- [ ] Нет секретов/транскриптов в логах:
      `docker compose -f deploy/docker-compose.yml --env-file deploy/.env logs api arq-worker | grep -iE 'bot-token|hook-secret'`
      → пусто.
- [ ] Настроен бэкап PostgreSQL (см. [operations/backup.md](operations/backup.md)):
      `pg_dump` по cron + сохранён `deploy/.env` (без `FERNET_KEY` бэкап БД
      бесполезен для токенов).

## Связанные документы

- [operations/deployment.md](operations/deployment.md) — деплой подробно
- [operations/security.md](operations/security.md) — секреты, HTTPS, Fernet, ротация
- [operations/monitoring.md](operations/monitoring.md) — логи, `/health`, Redis
- [operations/troubleshooting.md](operations/troubleshooting.md) — типовые проблемы
- [operations/backup.md](operations/backup.md) — бэкап
- [guides/how-max-bot-works.md](guides/how-max-bot-works.md)
- [guides/how-idempotency-works.md](guides/how-idempotency-works.md)
- [guides/how-multitenancy-works.md](guides/how-multitenancy-works.md)
- [index.md](index.md)
