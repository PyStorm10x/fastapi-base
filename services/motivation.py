"""«Дать пинка»: мотивационный разбор задач и финансов пользователя.

Текст генерируется без LLM — мгновенно и без внешних зависимостей.
Тон: неформальный, грубоватый (без матов), как начальник отчитывает
нерадивого подчинённого и подталкивает к действию. Основа — реальные
данные пользователя: задачи (открытые, выполненные, просроченные) и
финансовые операции из задач шаблона «Финансы».
"""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from tasks_app.models import Task, TaskStatus


@dataclass
class UserStats:
    total: int = 0
    open: int = 0
    done: int = 0
    cancelled: int = 0
    overdue: int = 0
    overdue_titles: list[str] = field(default_factory=list)
    open_titles: list[str] = field(default_factory=list)
    finance_count: int = 0
    income: float = 0.0
    expense: float = 0.0
    income_count: int = 0
    expense_count: int = 0

    @property
    def balance(self) -> float:
        return self.income - self.expense


def _as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value


def _to_float(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _status_value(status: Any) -> str:
    return status.value if hasattr(status, "value") else str(status)


def _finance_items(data: Any) -> list[dict[str, Any]]:
    if not isinstance(data, dict):
        return []
    items = data.get("items")
    if not isinstance(items, list):
        return []
    return [item for item in items if isinstance(item, dict)]


async def collect_user_stats(session: AsyncSession, user_id: int) -> UserStats:
    """Собирает статистику задач и финансов пользователя."""
    result = await session.scalars(select(Task).where(Task.user_id == user_id))
    tasks = list(result.all())
    stats = UserStats()
    now = datetime.now(UTC)

    for task in tasks:
        status = _status_value(task.status)
        if status == TaskStatus.cancelled.value:
            stats.cancelled += 1
            continue
        stats.total += 1
        if status == TaskStatus.done.value:
            stats.done += 1
        else:
            stats.open += 1
            if task.title:
                stats.open_titles.append(task.title)
            due = _as_utc(task.due_at)
            if due is not None and due < now:
                stats.overdue += 1
                if task.title:
                    stats.overdue_titles.append(task.title)
        if task.template_type == "finance":
            for item in _finance_items(task.extracted_data):
                amount = _to_float(item.get("amount"))
                stats.finance_count += 1
                if item.get("entry_type") == "income":
                    stats.income += amount
                    stats.income_count += 1
                else:
                    stats.expense += amount
                    stats.expense_count += 1
    return stats


def _money(value: float) -> str:
    rounded = round(value, 2)
    if rounded == int(rounded):
        number = f"{int(rounded):,}".replace(",", " ")
    else:
        number = f"{rounded:,.2f}".replace(",", " ").replace(".", ",")
    return f"{number} ₽"


def _pick(options: list[str], seed: int) -> str:
    return options[seed % len(options)]


def _join_titles(titles: list[str], limit: int = 3) -> str:
    shown: list[str] = []
    for title in titles[:limit]:
        text = " ".join(title.split())
        if len(text) > 60:
            text = text[:57].rstrip() + "…"
        shown.append(f"«{text}»")
    if len(titles) > limit:
        shown.append(f"и ещё {len(titles) - limit}")
    return ", ".join(shown)


def build_stimul_text(stats: UserStats, name: str | None = None) -> str:
    """Собирает мотивационный текст по статистике пользователя."""
    who = (name or "").strip() or "боец"
    seed = (
        stats.total * 7
        + stats.done * 3
        + stats.overdue * 5
        + stats.finance_count * 2
        + int(stats.balance)
    ) % 100000
    parts: list[str] = []

    if stats.total == 0 and stats.finance_count == 0:
        parts.append(
            f"Так, {who}. Я открыл портал, а там — пустота: ни одной задачи, "
            "ни одной финансовой операции. Ты вообще работаешь или только "
            "числишься в штате?"
        )
    else:
        parts.append(
            _pick(
                [
                    f"Так, {who}. Садимся разбирать твои «достижения».",
                    (
                        f"Слушай сюда, {who}. Отчёт по твоему хозяйству, "
                        "и отчёт неутешительный."
                    ),
                    f"Ну что, {who}, посмотрим, чем ты тут занимался.",
                ],
                seed,
            )
        )

    # --- Задачи ---
    if stats.total == 0:
        parts.append(
            "Задач — ноль. Ни одной строчки, ни одного дела. Даже записать, "
            "что надо сделать, не осилил."
        )
    else:
        line = (
            f"По задачам: в работе {stats.open}, выполнено {stats.done}, "
            f"просрочено {stats.overdue}."
        )
        if stats.overdue:
            titles = _join_titles(stats.overdue_titles)
            parts.append(
                line + f" Просроченное: {titles}. Это не «сроки поджимают», "
                "это ты поджимаешь дело. Сроки горят, а ты сидишь. Закрой "
                "просрочку в первую очередь, иначе грош цена твоей "
                "организованности."
            )
        elif stats.open == 0:
            parts.append(
                line + " Всё закрыто — хм, подозрительно. Либо ты молодец, "
                "либо задач было слишком мало. Расслабляться рано: план сам "
                "себя не сделает."
            )
        elif stats.open >= 5:
            parts.append(
                line + f" Открытых задач — {stats.open}, ты их насобирал, "
                "как коллекционер. Разберись с приоритетами и разгреби хотя "
                "бы три за сегодня. Хватит копить дела."
            )
        else:
            titles = _join_titles(stats.open_titles)
            suffix = f" В работе: {titles}." if titles else ""
            parts.append(
                line + f" Не стой над списком — бери и делай.{suffix} "
                "Закрыл — вычеркнул, не закрыл — не ной."
            )

    # --- Финансы ---
    if stats.finance_count == 0:
        parts.append(
            "По финансам — тишина: ни дохода, ни расхода. Либо ты ничего не "
            "тратишь (не верю), либо не фиксируешь. Деньги любят счёт, а не "
            "догадки. Начни записывать — и картина станет честной."
        )
    else:
        fin = (
            f"Финансы: доходы {_money(stats.income)}, расходы "
            f"{_money(stats.expense)}, баланс {_money(stats.balance)}."
        )
        if stats.balance < 0:
            parts.append(
                fin + f" Ты в минусе на {_money(abs(stats.balance))}. Расходы "
                "жрут больше, чем приходит. Режь лишнее, ищи доход — иначе "
                "дыра вырастет и сожрёт тебя вместе с амбициями."
            )
        elif stats.income_count == 0:
            parts.append(
                fin + " Одни расходы, ни одного дохода. Это не бизнес, это "
                "благотворительность наоборот. Пора уже что-то зарабатывать."
            )
        elif stats.expense > stats.income * 0.8:
            parts.append(
                fin + " Почти всё съедают расходы. Затяни пояс, выбрось "
                "лишнее из списка трат — баланс должен дышать, а не "
                "задыхаться."
            )
        else:
            parts.append(
                fin + " Баланс положительный — уже неплохо. Но не почивай на "
                "лаврах: закрепи результат, иначе всё растает."
            )

    # --- Финал ---
    if stats.total == 0 and stats.finance_count == 0:
        parts.append(
            "Короче. Пустой портал — это не «пока ничего не произошло», это "
            "твоё бездействие в чистом виде. Открой бота, наговори задачи, "
            "зафиксируй деньги — и чтобы через час тут было на что смотреть. "
            "Я проверю."
        )
    elif stats.overdue or stats.balance < 0:
        parts.append(
            "Итог простой: безделье — тоже выбор, только с плохими "
            "последствиями. Убери бардак в делах и деньгах. Я в тебя верю, "
            "но проверю. И не заставляй меня повторять."
        )
    else:
        parts.append(
            "Не расслабляйся: планку держи, сроки не срывай, деньги считай. "
            "Успех — это скучная последовательность правильных решений изо "
            "дня в день. Иди работай — я всё вижу."
        )

    return "\n\n".join(parts)
