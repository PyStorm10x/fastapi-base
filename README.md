# Что посмотреть? — FastAPI учебный проект

## 🚀 Быстрый запуск (5 минут)

```bash
# 1. Клонировать и перейти в папку
git clone <repository-url>
cd fastapi_base

# 2. Создать виртуальное окружение
python -m venv .venv
# Windows: .venv\Scripts\activate
# Linux/Mac: source .venv/bin/activate

# 3. Установить зависимости
pip install -r requirements.txt

# 4. Запустить Redis (Docker)
docker run -d --name wtw-redis -p 6379:6379 redis:7

# 5. Скопировать переменные окружения
cp .env.example .env

# 6. Запустить приложение
uvicorn main:app --reload

# 7. Открыть браузер: http://127.0.0.1:8000/docs
```

---

## 📡 API эндпоинты

### Пользователи (Аутентификация)

| Метод | Эндпоинт | Описание | Авторизация |
|-------|----------|----------|-------------|
| `POST` | `/users/register` | Регистрация нового пользователя | public |
| `POST` | `/users/login` | Вход в систему, получение JWT токена | public |

**Пример запроса на регистрацию:**
```bash
curl -X POST http://127.0.0.1:8000/users/register \
  -H "Content-Type: application/json" \
  -d '{"username": "user1", "password": "12345678"}'
```

**Пример ответа на логин:**
```json
{
  "access_token": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9...",
  "token_type": "bearer"
}
```

---

### Мирные мнения (CRUD)

| Метод | Эндпоинт | Описание | Авторизация |
|-------|----------|----------|-------------|
| `GET` | `/api/opinions` | Список мнений (с кэшированием Redis) | public |
| `POST` | `/api/opinions` | Создать мнение | **JWT required** |
| `GET` | `/api/opinions/{opinion_id}` | Получить мнение по ID | public |
| `PATCH` | `/api/opinions/{opinion_id}` | Частичное обновление мнения | **JWT required** |
| `DELETE` | `/api/opinions/{opinion_id}` | Удалить мнение | **JWT required** |
| `GET` | `/api/get-random-opinion` | Случайное мнение (404 если пусто) | public |

**Пример создания мнения (с токеном):**
```bash
curl -X POST http://127.0.0.1:8000/api/opinions \
  -H "Authorization: Bearer <токен>" \
  -H "Content-Type: application/json" \
  -d '{"title": "Дюна", "text": "Невероятно красивый фильм"}'
```

**Пример PATCH (обновление только title):**
```bash
curl -X PATCH http://127.0.0.1:8000/api/opinions/1 \
  -H "Authorization: Bearer <токен>" \
  -H "Content-Type: application/json" \
  -d '{"title": "Дюна: Часть вторая"}'
```

**Пример удаления:**
```bash
curl -X DELETE http://127.0.0.1:8000/api/opinions/1 \
  -H "Authorization: Bearer <токен>"
```

---

### WebSocket (Живые обновления)

| Эндпоинт | Описание |
|----------|----------|
| `ws://localhost:8000/ws/opinions` | Подscribe к событиям создания мнений. Все клиенты видят новые мнения мгновенно без перезагрузки страницы. |

**Как работает:**
1. Откройте страницу в двух вкладках браузера
2. Добавьте мнение через `/api/opinions` (с авторизацией)
3. Обе вкладки увидят новое мнение мгновенно, без перезагрузки страницы

---

## 🛠 Структура проекта

```
fastapi_base/
├── .env.example          # Переменные окружения
├── main.py               # Точка входа FastAPI
├── config.py             # Настройки (db_url, redis_url, secret_key)
├── requirements.txt      # Зависимости
├── .gitignore            # Игнорируемые файлы
├── alembic/              # Миграции базы данных
├── db.sqlite3            # База данных SQLite (автоматически создается)
├── static/               # Фронтенд (HTML + JS)
├── venv/                 # Виртуальное окружение
├── opinions_app/         # Приложение opinioms
│   ├── __init__.py
│   ├── router.py         # Все эндпоинты API
│   ├── schemas.py        # Pydantic схемы данных
│   ├── models.py         # SQLAlchemy ORM модели
│   ├── repository.py     # Запросы к БД
│   ├── services.py       # Бизнес-логика
│   ├── dependencies.py   # Пользовательские зависимости
│   └── users_router.py   # Эндпоны /users (register/login)
├── tasks.py              # Celery задачи (отправка писем)
├── celery_app.py         # Настройка Celery
├── auth.py               # JWT авторизация, passlib
├── database.py           # SQLAlchemy engine, session factory
├── redis_db.py           # Redis клиент
└── tests/                # Автотесты
    ├── conftest.py       # Фикстуры pytest
    ├── pytest.ini        # Настройка pytest-asyncio
    └── test_opinions.py  # Тесты API
```

---

## 📦 Зависимости

Основные пакеты в `requirements.txt`:
- `fastapi` — фреймворк API
- `uvicorn` — ASGI сервер
- `sqlalchemy` + `aiosqlite` — ORM и_async драйвер
- `alembic` — миграции БД
- `redis` — кэширование
- `passlib` + `pyjwt` — авторизация и хэширование
- `httpx` + `pytest` + `pytest-asyncio` — тестирование

---

## 🧪 Запуск тестов

```bash
cd fastapi_base
# Активировать venv (см. выше)
pytest tests/ -v
```

Все тесты проверяют:
- Создание и чтение мнений
- Валидацию данных (422 ошибки при неверных данных)
- Обработку 404 для несуществующих ID
- Частичное обновление PATCH
- Удаление и проверку что объект удален

---

## 📝 Переменные окружения (.env)

Создано на основе `.env.example`:
```
DB_URL=sqlite+aiosqlite:///db.sqlite3
REDIS_URL=redis://localhost:6379/0
SECRET_KEY=fastapi-study-secret-key-2024
ACCESS_TOKEN_EXPIRE_MINUTES=30
```

*Важно: В producción смените `SECRET_KEY` на надежный случайный ключ!*

---

## 🏗 Что изучает проект

Этот проект объединяет знания со всех 15 уроков курса:
- **Sprint 21**: FastAPI basics, routers, Pydantic, SQLAlchemy 2.0, Alembic, CRUD, JWT-auth, pytest
- **Sprint 22**: Redis кэширование (cache-aside), BackgroundTasks, Celery с очередями, WebSocket broadcast
- **Sprint 23**: CORS, OAuth2 структура, общая концепция

Проект демонстрирует построение полноценного API с авторизацией, кэшированием, фоновыми задачами и реальным временем обновлений.