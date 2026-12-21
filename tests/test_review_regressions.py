"""Регрессионные тесты дефектов, найденных при код-ревью.

Каждый тест воспроизводит конкретный дефект и остаётся в репозитории
как защита от регрессии. Тесты кросс-диалектные (SQLite + PostgreSQL),
поэтому проверяют инварианты в БД, а не конкретные исключения драйвера.
"""

import inspect

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

import worker
from main import app
from max_integration.client import MaxAPIUnavailable, MaxClient
from max_integration.models import VoiceMessage
from services.crypto import encrypt
from services.retry import retry_async
from settings_app.models import MaxBot
from tasks_app.models import Task

try:  # появляется после Фазы 3; до этого тест стриминга падает на ImportError
    from max_integration.client import MaxFileTooLarge
except ImportError:
    MaxFileTooLarge = None  # type: ignore[assignment]

MID = "same-mid-across-users"


class FakePool:
    def __init__(self) -> None:
        self.jobs: list[tuple] = []

    async def enqueue_job(self, name: str, *args) -> None:
        self.jobs.append((name, *args))


@pytest.fixture
def pool():
    fake = FakePool()
    app.state.arq_pool = fake
    try:
        yield fake
    finally:
        app.state.arq_pool = None


def _text_update(mid: str, text: str = "привет") -> dict:
    return {
        "update_type": "message_created",
        "timestamp": 123,
        "message": {
            "sender": {"user_id": 555, "is_bot": False},
            "recipient": {"chat_id": 777, "chat_type": "dialog"},
            "timestamp": 123,
            "body": {"mid": mid, "seq": 1, "text": text},
        },
    }


def _headers(secret: str) -> dict[str, str]:
    return {"X-Max-Bot-Api-Secret": secret}


async def _make_bot(factory, user_id: int, token: str, secret: str) -> None:
    async with factory() as session:
        session.add(
            MaxBot(
                user_id=user_id,
                bot_token_encrypted=encrypt(token),
                webhook_secret_encrypted=encrypt(secret),
                max_bot_id=f"bot-{user_id}",
                is_active=True,
            )
        )
        await session.commit()


# --- 1. Ретраи MAX API ------------------------------------------------


async def test_get_file_retries_on_5xx():
    """MAX API недоступен (503) — retry_async должен сделать 3 попытки.

    Дефект: MaxAPIUnavailable не нёс ни status_code, ни retryable,
    поэтому is_retryable() всегда возвращал False и ретрая не было.
    """
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(503)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        max_client = MaxClient(http_client=client, base_url="https://x")
        # MaxAPIUnavailable, а не любой Exception: иначе тест позеленел бы
        # на TypeError от несовпадения сигнатуры.
        with pytest.raises(MaxAPIUnavailable):
            await retry_async(lambda: max_client.get_file("tok", "fid"))

    assert calls == 3, f"ожидалось 3 попытки, фактически {calls}"


# --- 2. Границы bcrypt -------------------------------------------------


async def test_register_password_over_72_bytes_returns_422(client):
    """73 байта — bcrypt не принимает; должен быть 422, а не 500."""
    response = await client.post(
        "/auth/register",
        json={"email": "long@example.com", "password": "x" * 73},
    )
    assert response.status_code == 422


async def test_login_password_over_72_bytes_returns_401(client):
    """Логин с заведомо длинным паролем — 401, а не 500 из bcrypt."""
    await client.post(
        "/auth/register",
        json={"email": "short@example.com", "password": "secret123"},
    )
    response = await client.post(
        "/auth/login",
        data={"username": "short@example.com", "password": "y" * 73},
    )
    assert response.status_code == 401


# --- 3. Регистр и пробелы в email --------------------------------------


async def test_email_is_normalized_on_register(client):
    """Email нормализуется: пробелы и регистр не должны сохраняться."""
    response = await client.post(
        "/auth/register",
        json={"email": "  Ivan@Example.COM  ", "password": "secret123"},
    )
    assert response.status_code == 201
    assert response.json()["email"] == "ivan@example.com"


async def test_login_is_case_insensitive(client):
    """Регистрация 'Ivan@Mail.RU' → вход по 'ivan@mail.ru' работает."""
    await client.post(
        "/auth/register",
        json={"email": "Ivan@Mail.RU", "password": "secret123"},
    )
    response = await client.post(
        "/auth/login",
        data={"username": "ivan@mail.ru", "password": "secret123"},
    )
    assert response.status_code == 200


# --- 4. Кросс-тенантность webhook --------------------------------------


async def test_two_users_same_mid_do_not_collide(client, db_engine, pool):
    """Одинаковый mid у разных пользователей не должен связываться.

    Дефект: max_message_id имел глобальный UNIQUE, а select в webhook
    не фильтровал по user_id — пользователь B получал запись A.
    """
    await client.post(
        "/auth/register",
        json={"email": "u1@example.com", "password": "secret123"},
    )
    await client.post(
        "/auth/register",
        json={"email": "u2@example.com", "password": "secret123"},
    )
    factory = async_sessionmaker(db_engine, expire_on_commit=False)
    await _make_bot(factory, 1, "token-1", "secret-1")
    await _make_bot(factory, 2, "token-2", "secret-2")

    first = await client.post(
        "/webhooks/max/1",
        json=_text_update(MID),
        headers=_headers("secret-1"),
    )
    second = await client.post(
        "/webhooks/max/2",
        json=_text_update(MID),
        headers=_headers("secret-2"),
    )
    assert first.status_code == 200
    assert second.status_code == 200

    async with factory() as session:
        rows = (
            (await session.execute(select(VoiceMessage).order_by(VoiceMessage.id)))
            .scalars()
            .all()
        )

    # Каждый пользователь получил СВОЮ запись, привязанную к себе.
    assert len(rows) == 2, f"ожидалось 2 voice_message, фактически {len(rows)}"
    assert [row.user_id for row in rows] == [1, 2]

    # Обе задачи поставлены в очередь, каждая на свой voice_message_id.
    assert len(pool.jobs) == 2
    assert pool.jobs[0][1] != pool.jobs[1][1]


# --- 5. Обрезка длинных строк ------------------------------------------


async def test_oversized_title_is_truncated():
    """Заголовок длиннее String(500) обрезается, а не роняет запись.

    Дефект: PostgreSQL выбрасывал DataError (не IntegrityError),
    который воркер не ловил → ARQ перезапускал весь пайплайн.

    Путь — воркер: Task создаётся напрямую из вывода LLM, минуя
    TaskCreate (там max_length=500 отработал бы раньше).
    """
    assert worker._truncate("t" * 5000, 500) == "t" * 500
    assert worker._truncate(None, 500) is None
    assert worker._truncate("короткий", 500) == "короткий"

    # Границы колонок совпадают с моделью.

    columns = {c.name: c.type for c in Task.__table__.columns}
    assert columns["title"].length == worker._MAX_TITLE_LEN
    assert columns["assignee"].length == worker._MAX_ASSIGNEE_LEN


async def test_oversized_max_message_id_is_truncated(client, db_engine, pool):
    """mid длиннее String(128) обрезается на webhook, а не даёт 500."""
    await client.post(
        "/auth/register",
        json={"email": "mid@example.com", "password": "secret123"},
    )
    factory = async_sessionmaker(db_engine, expire_on_commit=False)
    await _make_bot(factory, 1, "token", "secret")

    response = await client.post(
        "/webhooks/max/1",
        json=_text_update("m" * 500),
        headers=_headers("secret"),
    )
    assert response.status_code == 200

    async with factory() as session:
        row = await session.scalar(select(VoiceMessage))

    assert row is not None
    assert len(row.max_message_id) <= 128


# --- 6. PATCH с явным null ---------------------------------------------


async def test_patch_title_null_returns_422(client):
    """{"title": null} — 422, а не 500 из NOT NULL constraint."""
    await client.post(
        "/auth/register",
        json={"email": "patch@example.com", "password": "secret123"},
    )
    login = await client.post(
        "/auth/login",
        data={"username": "patch@example.com", "password": "secret123"},
    )
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    created = await client.post(
        "/tasks", json={"title": "Задача", "source": "text"}, headers=headers
    )
    task_id = created.json()["id"]

    response = await client.patch(
        f"/tasks/{task_id}", json={"title": None}, headers=headers
    )
    assert response.status_code == 422

    # Задача осталась целой.
    fetched = await client.get(f"/tasks/{task_id}", headers=headers)
    assert fetched.json()["title"] == "Задача"


async def test_patch_status_null_returns_422(client):
    await client.post(
        "/auth/register",
        json={"email": "patch2@example.com", "password": "secret123"},
    )
    login = await client.post(
        "/auth/login",
        data={"username": "patch2@example.com", "password": "secret123"},
    )
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    created = await client.post(
        "/tasks", json={"title": "Задача", "source": "text"}, headers=headers
    )
    task_id = created.json()["id"]

    response = await client.patch(
        f"/tasks/{task_id}", json={"status": None}, headers=headers
    )
    assert response.status_code == 422


# --- 7. Стриминг файлов с лимитом --------------------------------------


class _CountingStream(httpx.AsyncByteStream):
    """Поток, считающий сколько байт реально прочитал потребитель."""

    def __init__(self, total: int, chunk: int = 64 * 1024) -> None:
        self.total = total
        self.chunk = chunk
        self.read_bytes = 0

    async def __aiter__(self):
        remaining = self.total
        while remaining > 0:
            size = min(self.chunk, remaining)
            remaining -= size
            self.read_bytes += size
            yield b"x" * size


async def test_get_file_stops_reading_at_limit():
    """get_file обрывает чтение на лимите, а не грузит файл целиком."""
    # Явная проверка контракта: без параметра max_bytes файл
    # качается целиком и лимит применяется уже в памяти.
    parameters = inspect.signature(MaxClient.get_file).parameters
    assert "max_bytes" in parameters, (
        "MaxClient.get_file не принимает max_bytes — файл читается целиком"
    )

    stream = _CountingStream(10 * 1024 * 1024)
    limit = 1024 * 1024

    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, stream=stream)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        max_client = MaxClient(http_client=client, base_url="https://x")
        with pytest.raises(MaxFileTooLarge):
            await max_client.get_file("tok", "fid", max_bytes=limit)

    # Главное: в память не ушёл весь файл. Прочитано строго меньше
    # 10 МБ (внутренняя буферизация httpx может дать запас).
    assert stream.read_bytes < 10 * 1024 * 1024, (
        f"прочитано {stream.read_bytes} байт — файл качается целиком"
    )


# --- 8. Rate limiting и security-заголовки -----------------------------


async def test_login_rate_limit_returns_429(client):
    """После серии неудачных попыток входа — 429, а не бесконечный доступ."""
    await client.post(
        "/auth/register",
        json={"email": "rl@example.com", "password": "secret123"},
    )
    statuses = set()
    for _ in range(30):
        response = await client.post(
            "/auth/login",
            data={"username": "rl@example.com", "password": "wrong"},
        )
        statuses.add(response.status_code)

    assert 429 in statuses, f"rate limit не сработал, коды: {statuses}"


async def test_security_headers_present(client):
    response = await client.get("/health")
    assert response.headers.get("x-content-type-options") == "nosniff"
    assert response.headers.get("x-frame-options") == "DENY"
