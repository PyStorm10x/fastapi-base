import logging
from typing import Any

from fastapi import APIRouter, Query, WebSocket

from auth import decode_token

logger = logging.getLogger(__name__)


class ConnectionManager:
    """In-memory broadcast per user_id.

    publish_local вызывается subscriber-ом Redis Pub/Sub (или напрямую
    роутерами в том же процессе). Публикация из воркера идёт через
    Redis PUBLISH в канал ws:events (max_integration/events.py).
    """

    def __init__(self) -> None:
        self._connections: dict[int, set[WebSocket]] = {}

    async def connect(self, user_id: int, websocket: WebSocket) -> None:
        await websocket.accept()
        self._connections.setdefault(user_id, set()).add(websocket)

    def disconnect(self, user_id: int, websocket: WebSocket) -> None:
        sockets = self._connections.get(user_id)
        if not sockets:
            return
        sockets.discard(websocket)
        if not sockets:
            self._connections.pop(user_id, None)

    async def publish_local(
        self, user_id: int, event: str, data: dict[str, Any]
    ) -> None:
        sockets = list(self._connections.get(user_id, ()))
        if not sockets:
            return
        message = {"event": event, "data": data}
        for websocket in sockets:
            try:
                await websocket.send_json(message)
            except Exception:  # noqa: BLE001
                self.disconnect(user_id, websocket)


ws_manager = ConnectionManager()

router = APIRouter(tags=["websocket"])


@router.websocket("/ws/tasks")
async def tasks_websocket(websocket: WebSocket, token: str = Query(default="")) -> None:
    # Осознанный trade-off по спецификации: токен передаётся в query-параметре
    # и может попасть в access-логи. Для продакшена рекомендуется
    # cookie / Authorization-header.
    payload = decode_token(token) if token else None
    subject = payload.get("sub") if payload else None
    try:
        user_id = int(subject) if subject is not None else None
    except (TypeError, ValueError):
        user_id = None

    if user_id is None:
        await websocket.close(code=1008)
        return

    await ws_manager.connect(user_id, websocket)
    try:
        while True:
            # receive_text может бросить не только WebSocketDisconnect:
            # при обрыве сети без корректного close-фрейма —
            # ConnectionResetError/RuntimeError. Ловим всё, иначе сокет
            # навсегда остаётся в _connections (утечка памяти).
            await websocket.receive_text()
    except Exception as exc:  # noqa: BLE001
        logger.debug("WebSocket receive ended: %s", type(exc).__name__)
    finally:
        ws_manager.disconnect(user_id, websocket)
