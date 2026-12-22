from typing import Annotated

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from database import get_async_session
from kanban_app import services
from kanban_app.schemas import (
    KanbanBoardRead,
    KanbanCardCreate,
    KanbanCardRead,
    KanbanCardUpdate,
    KanbanColumnRead,
    KanbanColumnsUpdate,
)
from tasks_app.websocket import ws_manager
from users_app.dependencies import get_current_user
from users_app.models import User

router = APIRouter(prefix="/kanban", tags=["kanban"])

SessionDep = Annotated[AsyncSession, Depends(get_async_session)]
CurrentUserDep = Annotated[User, Depends(get_current_user)]


async def _board(session: AsyncSession, user: User) -> KanbanBoardRead:
    cards = await services.list_cards(session, user.id)
    return KanbanBoardRead(
        columns=[KanbanColumnRead(**column) for column in services.board_columns(user)],
        cards=[KanbanCardRead.model_validate(card) for card in cards],
    )


@router.get("", response_model=KanbanBoardRead)
async def get_board(
    current_user: CurrentUserDep,
    session: SessionDep,
) -> KanbanBoardRead:
    return await _board(session, current_user)


@router.put("/columns", response_model=KanbanBoardRead)
async def update_columns(
    payload: KanbanColumnsUpdate,
    current_user: CurrentUserDep,
    session: SessionDep,
) -> KanbanBoardRead:
    await services.update_columns(session, current_user, payload)
    await ws_manager.publish_local(current_user.id, "kanban_updated", {})
    return await _board(session, current_user)


@router.post(
    "/cards", response_model=KanbanCardRead, status_code=status.HTTP_201_CREATED
)
async def create_card(
    payload: KanbanCardCreate,
    current_user: CurrentUserDep,
    session: SessionDep,
):
    card = await services.create_card(session, current_user.id, payload)
    await ws_manager.publish_local(
        current_user.id,
        "kanban_updated",
        {"id": card.id},
    )
    return card


@router.patch("/cards/{card_id}", response_model=KanbanCardRead)
async def update_card(
    card_id: int,
    payload: KanbanCardUpdate,
    current_user: CurrentUserDep,
    session: SessionDep,
):
    card = await services.update_card(session, current_user.id, card_id, payload)
    await ws_manager.publish_local(
        current_user.id,
        "kanban_updated",
        {"id": card.id},
    )
    return card


@router.delete("/cards/{card_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_card(
    card_id: int,
    current_user: CurrentUserDep,
    session: SessionDep,
) -> Response:
    await services.delete_card(session, current_user.id, card_id)
    await ws_manager.publish_local(
        current_user.id,
        "kanban_updated",
        {"deleted": card_id},
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
