# Auth API

## TL;DR

Модуль `users_app` отвечает за регистрацию (`POST /auth/register`), вход
(`POST /auth/login`) и текущего пользователя (`GET /auth/me`). Пароли
хэшируются bcrypt (`auth.py`), access-токен — JWT HS256 с `sub = user_id`.
Регистрация и вход публичные, `/auth/me` требует Bearer JWT.

## Аутентификация

- `/auth/register`, `/auth/login`, `/auth/portal-link` — публичные
  (`/auth/login` — 10/мин, `/auth/register` — 5/час, `/auth/portal-link` —
  60/мин на реальный IP клиента: учитываются `X-Real-Ip` / первый адрес
  `X-Forwarded-For`, которые проставляет Traefik; см.
  `main.py::_client_ip`, `services/ratelimit.py`).
- `/auth/me` — `Authorization: Bearer <access_token>`.

## Эндпоинты

### POST /auth/register

**Аутентификация:** нет
**Описание:** Создать пользователя. Код: `users_app/router.py:18–29`.

**Тело запроса** (`users_app/schemas.py::UserCreate`):

```json
{
  "email": "master@example.com",
  "password": "secret123"
}
```

Ограничения: `email` — 3..255 символов, `password` — 6..128 символов.

**Ответ 201** (`UserRead`):

```json
{
  "id": 1,
  "email": "master@example.com",
  "display_name": null,
  "created_at": "2026-12-18T10:00:00Z"
}
```

`display_name` заполняется из профиля MAX (`first_name` + `last_name`) при
создании аккаунта через общего бота; для email-регистрации — `null`. Портал
показывает имя пользователя вместо внутреннего ID.

**Ошибки:**

| Код | Когда | Тело |
|---|---|---|
| 409 | Email уже зарегистрирован (`EmailAlreadyExistsError`) | `{"detail": "Email already registered"}` |
| 422 | Невалидные поля (длина, типы) | `{"detail": [...]}` |

Пароль в ответе не возвращается; в БД хранится `hashed_password` (bcrypt,
`auth.py::hash_password`). Гонка двух регистраций ловится через
`IntegrityError` → `EmailAlreadyExistsError` (`users_app/services.py:16–22`).

**Пример curl:**

```bash
curl -X POST http://localhost:8000/auth/register \
  -H "Content-Type: application/json" \
  -d '{"email": "master@example.com", "password": "secret123"}'
```

Исходный код: `users_app/router.py`, `users_app/services.py`, `users_app/schemas.py`

---

### POST /auth/login

**Аутентификация:** нет
**Описание:** Проверить email/пароль и выдать access-токен. Код:
`users_app/router.py:32–47`.

**Тело запроса:** `application/x-www-form-urlencoded` (не JSON!) —
`OAuth2PasswordRequestForm`:

| Поле | Что передавать |
|---|---|
| `username` | email пользователя |
| `password` | пароль |

**Ответ 200** (`Token`):

```json
{
  "access_token": "eyJhbGciOiJIUzI1NiIs...",
  "token_type": "bearer"
}
```

Токен: HS256, `sub = str(user.id)`, `exp = now + JWT_EXPIRE_MINUTES`
(`auth.py:19–22`). Время жизни настраивается `JWT_EXPIRE_MINUTES`
(по умолчанию 60 минут).

**Ошибки:**

| Код | Когда | Тело |
|---|---|---|
| 401 | Неверный email или пароль | `{"detail": "Incorrect email or password"}` + `WWW-Authenticate: Bearer` |
| 422 | Нет полей формы | `{"detail": [...]}` |

**Пример curl:**

```bash
curl -X POST http://localhost:8000/auth/login \
  -H "Content-Type: application/x-www-form-urlencoded" \
  -d "username=master@example.com&password=secret123"
```

Исходный код: `users_app/router.py`, `users_app/services.py`, `auth.py`

---

### POST /auth/portal-link

**Аутентификация:** нет (токен передаётся в теле)
**Описание:** Обменять ссылку-вход из MAX-бота на обычный access-токен.
Код: `users_app/router.py::portal_link_login`.

**Тело запроса** (`PortalLinkRequest`):

```json
{"token": "<JWT из ссылки /portal/enter?token=...>"}
```

Токен ссылки — JWT HS256 с `purpose="portal_link"` и `sub=user_id`,
выдаётся ботом (`auth.py::create_portal_link_token`, TTL
`PORTAL_LINK_EXPIRE_MINUTES`, по умолчанию 7 дней). Такой токен **не**
принимается как Bearer для API (`get_current_user` отклоняет любой JWT с
`purpose`) и не даёт доступа к чужому аккаунту: `user_id` берётся из
подписанного токена. Аккаунт должен быть создан через бота
(`users.max_user_id IS NOT NULL`).

**Ответ 200** (`Token`): обычный `access_token` (см. `/auth/login`).

**Ошибки:**

| Код | Когда | Тело |
|---|---|---|
| 401 | Битый/просроченный токен, `purpose` не тот, аккаунт не найден или не из бота | `{"detail": "Invalid or expired portal link"}` |
| 422 | Пустой `token` | `{"detail": [...]}` |
| 429 | Превышен лимит 60 запросов/мин на IP клиента | `{"detail": "Too many requests"}` |

Обмен идемпотентен (один и тот же токен можно открывать повторно до истечения
`PORTAL_LINK_EXPIRE_MINUTES`), поэтому отдельный жёсткий лимит не нужен:
ссылка защищена подписью JWT. Страница `/portal/enter` различает `429` и
`401/403` и показывает соответствующий текст («Слишком много попыток…» или
«Ссылка устарела…»).

Страница `/portal/enter?token=...` (`templates/portal_enter.html`) сама
вызывает этот эндпоинт, сохраняет `access_token` в `localStorage` и
перенаправляет на `/portal`.

**Пример curl:**

```bash
curl -X POST http://localhost:8000/auth/portal-link \
  -H "Content-Type: application/json" \
  -d '{"token": "<portal_link_token>"}'
```

---

### GET /auth/me

**Аутентификация:** Bearer JWT
**Описание:** Вернуть текущего пользователя. Код:
`users_app/router.py::read_me`.

**Ответ 200** (`UserRead`):

```json
{
  "id": 1,
  "email": "master@example.com",
  "display_name": "Станислав Иванов",
  "created_at": "2026-12-18T10:00:00Z"
}
```

**Ошибки:**

| Код | Когда | Тело |
|---|---|---|
| 401 | Нет заголовка, битый/истёкший токен, пользователь из `sub` не найден | `{"detail": "Could not validate credentials"}` |

Проверка: `users_app/dependencies.py::get_current_user` — декодирует JWT,
берёт `sub`, приводит к `int`, ищет пользователя в БД.

**Пример curl:**

```bash
curl http://localhost:8000/auth/me \
  -H "Authorization: Bearer <access_token>"
```

Исходный код: `users_app/router.py`, `users_app/dependencies.py`, `auth.py`

## Связанные документы

- [README.md](README.md) — обзор API и коды ошибок
- [../guides/how-request-id-works.md](../guides/how-request-id-works.md) — `request_id` в логах запросов
- [../operations/security.md](../operations/security.md) — `JWT_SECRET`, ротация
- [../development/testing.md](../development/testing.md) — тесты `tests/test_auth.py`
