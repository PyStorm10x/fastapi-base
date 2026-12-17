async def _register(client, email: str, password: str = "secret123"):
    return await client.post(
        "/auth/register", json={"email": email, "password": password}
    )


async def _login(client, email: str, password: str = "secret123"):
    return await client.post(
        "/auth/login",
        data={"username": email, "password": password},
    )


async def test_register_returns_201(client):
    response = await _register(client, "a@example.com")
    assert response.status_code == 201
    data = response.json()
    assert data["email"] == "a@example.com"
    assert "hashed_password" not in data
    assert "password" not in data


async def test_register_duplicate_email_returns_409(client):
    await _register(client, "dup@example.com")
    response = await _register(client, "dup@example.com")
    assert response.status_code == 409


async def test_login_valid_returns_token(client):
    await _register(client, "login@example.com")
    response = await _login(client, "login@example.com")
    assert response.status_code == 200
    data = response.json()
    assert data["access_token"]
    assert data["token_type"] == "bearer"


async def test_login_invalid_returns_401(client):
    await _register(client, "wrong@example.com")
    response = await _login(client, "wrong@example.com", "badpass")
    assert response.status_code == 401


async def test_me_with_token_returns_200(client):
    await _register(client, "me@example.com")
    login = await _login(client, "me@example.com")
    token = login.json()["access_token"]
    response = await client.get(
        "/auth/me", headers={"Authorization": f"Bearer {token}"}
    )
    assert response.status_code == 200
    assert response.json()["email"] == "me@example.com"


async def test_me_without_token_returns_401(client):
    response = await client.get("/auth/me")
    assert response.status_code == 401


async def test_me_with_broken_token_returns_401(client):
    response = await client.get(
        "/auth/me", headers={"Authorization": "Bearer not.a.valid.token"}
    )
    assert response.status_code == 401
