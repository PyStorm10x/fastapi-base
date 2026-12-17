# Auth API

## TL;DR

Модуль `users_app` отвечает за регистрацию (`POST /auth/register`), вход
(`POST /auth/login`) и текущего пользователя (`GET /auth/me`). Пароли
хэшируются bcrypt (`auth.py`), access-токен — JWT HS256 с `sub = user_id`.
Регистрация и вход публичные, `/auth/me` требует Bearer JWT.

## Аутентификация

- `/auth/register`, `/auth/login` — публичные.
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
  "created_at": "2026-12-18T10:00:00Z"
}
```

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

### GET /auth/me

**Аутентификация:** Bearer JWT
**Описание:** Вернуть текущего пользователя. Код:
`users_app/router.py:50–54`.

**Ответ 200** (`UserRead`):

```json
{
  "id": 1,
  "email": "master@example.com",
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
