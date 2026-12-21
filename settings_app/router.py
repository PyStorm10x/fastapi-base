from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from config import settings
from database import get_async_session
from max_integration.client import (
    MaxAPIError,
    MaxAPIUnavailable,
    MaxAuthError,
    MaxClient,
    get_max_client,
)
from settings_app import services
from settings_app.schemas import (
    MaxBotSettingsRead,
    MaxBotSettingsSaved,
    MaxBotSettingsWrite,
    PromptsRead,
    PromptsWrite,
    TemplateInfo,
    TemplateRead,
    TemplateWrite,
)
from users_app.dependencies import get_current_user
from users_app.models import User

router = APIRouter(prefix="/settings", tags=["settings"])

SessionDep = Annotated[AsyncSession, Depends(get_async_session)]
CurrentUserDep = Annotated[User, Depends(get_current_user)]
MaxClientDep = Annotated[MaxClient, Depends(get_max_client)]


@router.get("/max", response_model=MaxBotSettingsRead)
async def read_max_settings(
    current_user: CurrentUserDep,
    session: SessionDep,
) -> MaxBotSettingsRead:
    bot = await services.get_bot_settings(session, current_user.id)
    if bot is None:
        return MaxBotSettingsRead()
    return MaxBotSettingsRead(
        max_bot_id=bot.max_bot_id,
        is_active=bot.is_active,
        has_token=bool(bot.bot_token_encrypted),
    )


@router.put("/max", response_model=MaxBotSettingsSaved)
async def write_max_settings(
    payload: MaxBotSettingsWrite,
    current_user: CurrentUserDep,
    session: SessionDep,
    max_client: MaxClientDep,
) -> MaxBotSettingsSaved:
    try:
        await services.save_bot_settings(
            session,
            current_user.id,
            payload.bot_token,
            payload.webhook_secret,
            max_client,
            settings.max_webhook_base_url,
        )
    except MaxAuthError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Bot token rejected by MAX",
        ) from exc
    except MaxAPIUnavailable as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="MAX API is unavailable",
        ) from exc
    except MaxAPIError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="MAX API error",
        ) from exc
    return MaxBotSettingsSaved()


@router.get("/template", response_model=TemplateRead)
async def read_template_settings(
    current_user: CurrentUserDep,
    session: SessionDep,
) -> TemplateRead:
    current = await services.get_extraction_template(session, current_user.id)
    available = [TemplateInfo(**item) for item in services.list_available_templates()]
    return TemplateRead(current=current, available=available)


@router.put("/template", response_model=MaxBotSettingsSaved)
async def write_template_settings(
    payload: TemplateWrite,
    current_user: CurrentUserDep,
    session: SessionDep,
) -> MaxBotSettingsSaved:
    try:
        await services.set_extraction_template(
            session, current_user.id, payload.template
        )
    except (KeyError, ValueError) as exc:
        raise HTTPException(
            status_code=422,
            detail=f"Unknown template: {payload.template}",
        ) from exc
    return MaxBotSettingsSaved()


@router.get("/prompts", response_model=PromptsRead)
async def read_prompt_settings(
    current_user: CurrentUserDep,
    session: SessionDep,
) -> PromptsRead:
    data = await services.get_prompt_settings(session, current_user.id)
    return PromptsRead(**data)


@router.put("/prompts", response_model=MaxBotSettingsSaved)
async def write_prompt_settings(
    payload: PromptsWrite,
    current_user: CurrentUserDep,
    session: SessionDep,
) -> MaxBotSettingsSaved:
    await services.set_prompt_settings(
        session,
        current_user.id,
        stimul_prompt=payload.stimul_prompt,
        advice_prompt=payload.advice_prompt,
        stimul_max_chars=payload.stimul_max_chars,
        advice_max_chars=payload.advice_max_chars,
    )
    return MaxBotSettingsSaved()
