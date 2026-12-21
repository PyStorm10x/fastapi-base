from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.ext.asyncio import AsyncSession

from database import get_async_session
from services.extraction_templates import list_templates
from tasks_app import repository
from users_app.dependencies import get_current_user
from users_app.models import User

TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

router = APIRouter(tags=["portal"])


@router.get("/", include_in_schema=False)
async def root() -> RedirectResponse:
    """Корень сайта ведёт на страницу входа."""
    return RedirectResponse("/login")


@router.get("/login", response_class=HTMLResponse)
async def login_page(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(request, "login.html")


@router.get("/register", response_class=HTMLResponse)
async def register_page(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(request, "register.html")


@router.get("/portal/enter", response_class=HTMLResponse)
async def portal_enter_page(request: Request) -> HTMLResponse:
    """Страница входа по ссылке из MAX-бота (/portal/enter?token=...)."""
    return templates.TemplateResponse(request, "portal_enter.html")


@router.get("/portal", response_class=HTMLResponse)
async def portal_page(request: Request) -> HTMLResponse:
    """Портал: обзор, задачи, финансы и настройки (вкладки на клиенте)."""
    return templates.TemplateResponse(request, "portal.html")


@router.get("/portal/tasks", response_class=HTMLResponse)
async def tasks_page(request: Request) -> HTMLResponse:
    """Старый адрес списка задач — открывает портал на вкладке «Задачи»."""
    return templates.TemplateResponse(request, "portal.html")


@router.get("/portal/tasks/items", response_class=HTMLResponse)
async def tasks_items(
    request: Request,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_async_session)],
) -> HTMLResponse:
    items, total = await repository.list_tasks(session, current_user.id)
    titles = {entry["name"]: entry["title_ru"] for entry in list_templates()}
    for item in items:
        item.template_title = titles.get(item.template_type, item.template_type)
    return templates.TemplateResponse(
        request,
        "tasks_items.html",
        {"tasks": items, "total": total},
    )
