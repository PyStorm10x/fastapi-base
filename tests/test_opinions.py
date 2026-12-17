"""Тесты API «Что посмотреть?»"""

import pytest

from tests.conftest import client


async def test_create_opinion(client):
    payload = {"title": "Дюна", "text": "Невероятно красивый фильм"}
    response = await client.post("/api/opinions", json=payload)
    assert response.status_code == 201
    data = response.json()
    assert data["id"] == 1
    assert data["title"] == "Дюна"
    assert data["text"] == payload["text"]


async def test_get_opinion(client):
    await client.post("/api/opinions", json={"title": "Дюна", "text": "Невероятно красивый фильм"})
    response = await client.get("/api/opinions/1")
    assert response.status_code == 200
    assert response.json()["title"] == "Дюна"


async def test_get_missing_opinion(client):
    response = await client.get("/api/opinions/999")
    assert response.status_code == 404
    assert response.json()["detail"] == "Мнение не найдено"


async def test_create_with_empty_title(client):
    payload = {"title": "", "text": "Невероятно красивый фильм"}
    response = await client.post("/api/opinions", json=payload)
    assert response.status_code == 422
    errors = response.json()["detail"]
    assert any(err["loc"][-1] == "title" for err in errors)


async def test_update_partial(client):
    await client.post("/api/opinions", json={"title": "Дюна", "text": "Невероятно красивый фильм"})
    response = await client.patch("/api/opinions/1", json={"title": "Дюна: Часть вторая"})
    assert response.status_code == 200
    data = response.json()
    assert data["title"] == "Дюна: Часть вторая"
    assert data["text"] == "Невероятно красивый фильм"


async def test_delete_opinion(client):
    await client.post("/api/opinions", json={"title": "Дюна", "text": "Невероятно красивый фильм"})
    response = await client.delete("/api/opinions/1")
    assert response.status_code == 204
    response = await client.get("/api/opinions/1")
    assert response.status_code == 404


async def test_random_opinion_empty_db(client):
    response = await client.get("/api/get-random-opinion")
    assert response.status_code == 404


async def test_random_opinion(client):
    for title in ["Дюна", "Бегущий по лезвию", "Интерстеллар"]:
        await client.post("/api/opinions", json={"title": title, "text": "Отличный фильм для вечера"})
    response = await client.get("/api/get-random-opinion")
    assert response.status_code == 200
    assert response.json()["title"] in ["Дюна", "Бегущий по лезвию", "Интерстеллар"]