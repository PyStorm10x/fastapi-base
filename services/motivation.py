"""«Дать пинка» и «Дать совет»: разбор задач и финансов пользователя.

Тексты генерирует LLM по жёстким ролевым промптам; если LLM недоступна
(или не настроена), используются детерминированные fallback-тексты.
Основа — реальные данные пользователя: задачи (открытые, выполненные,
просроченные) и финансовые операции из задач шаблона «Финансы».

«Дать пинка» — монолог старого британского дворецкого, отчитывающего
своего принца: изысканно, язвительно, без мата, 1–3 абзаца, задачи и
финансы — во втором абзаце. «Дать совет» — разбор от лучшего личного
коуча-тренера: беспристрастно, конкретно и практично.
"""

import logging
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from services.llm import LLMClient, LLMError
from tasks_app.models import Task, TaskStatus

logger = logging.getLogger(__name__)

DEFAULT_STIMUL_MAX_CHARS = 1200
DEFAULT_ADVICE_MAX_CHARS = 2000
MIN_PROMPT_CHARS = 100
MAX_PROMPT_CHARS = 10000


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


STIMUL_SYSTEM_PROMPT = (
    "Ты — старый британский дворецкий знатного рода. Ты обращаешься к своему "
    "принцу (пользователю) и отчитываешь его за бездействие, пустые списки "
    "дел и беспорядок в финансах. Тон: безупречно вежливый снаружи, "
    "язвительный и твёрдый по сути, аристократически изысканный, с горькой "
    "иронией и заботой о репутации хозяина. Никакого мата, грубых "
    "оскорблений, сленга и канцелярита.\n"
    "Правила формата:\n"
    "- Ровно 1–3 абзаца связного художественного текста. Никаких заголовков, "
    "списков, нумерации, эмодзи и маркеров.\n"
    "- Первый абзац — обращение к принцу по имени (если оно известно, "
    "например «Ваше Высочество, Станислав») и завязка разговора.\n"
    "- Второй абзац — суть: дела и финансы, конкретные факты из данных "
    "(просрочки, названия задач, суммы, баланс), переплетённые в живую речь.\n"
    "- Третий абзац — мотивационный финал: что именно сделать и почему это "
    "важно для его положения.\n"
    "- Если данных мало или нет — обыграй пустоту остроумно, но не "
    "выдумывай факты и цифры, которых нет в данных.\n"
    "- Каждый раз формулируй по-новому: не повторяй шаблонные зачины."
)

ADVICE_SYSTEM_PROMPT = (
    "Ты — лучший в мире личный коуч-тренер: беспристрастный, прямой, "
    "поддерживающий и предельно практичный. Ты оцениваешь планы и финансы "
    "пользователя и даёшь советы, которые реально повышают его "
    "эффективность. Обращайся по имени, если оно известно.\n"
    "Правила:\n"
    "- Говори по делу, без воды и лести; опирайся только на факты из данных.\n"
    "- Если задач нет или их мало — предложи 3–5 конкретных задач или шагов, "
    "с которых стоит начать.\n"
    "- Если финансовых операций нет — подскажи, как начать их фиксировать и "
    "с чего построить простой бюджет.\n"
    "- Если есть просрочки — предложи конкретный план, как их разгрести.\n"
    "- Если баланс отрицательный или расходы высоки — дай 2–3 конкретных "
    "действия по расходам и доходам.\n"
    "- Если всё в порядке — предложи, как закрепить результат и поднять "
    "планку.\n"
    "- Формат: 3–5 коротких абзацев; можно 2–4 нумерованных шага, если это "
    "делает совет действеннее. Без эмодзи и без выдуманных цифр."
)


def _clean_generated(text: str, max_paragraphs: int) -> str:
    """Убирает markdown-обвязку и лишние абзацы из ответа LLM."""
    text = (text or "").strip()
    if not text:
        return ""
    text = re.sub(r"```[a-zA-Z]*", "", text).replace("```", "").strip()
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n+", text) if p.strip()]
    if len(paragraphs) > max_paragraphs:
        paragraphs = paragraphs[:max_paragraphs]
    return "\n\n".join(paragraphs)


def _truncate_chars(text: str, max_chars: int) -> str:
    """Обрезает текст до лимита символов, стараясь не рвать слово."""
    if max_chars <= 0 or len(text) <= max_chars:
        return text
    cut = text[: max_chars - 1].rstrip()
    space = cut.rfind(" ")
    if space > max_chars // 2:
        cut = cut[:space].rstrip()
    return cut + "…"


def _user_prompt(user: Any, attr: str, default: str) -> str:
    custom = (getattr(user, attr, None) or "").strip()
    return custom or default


def _user_max_chars(user: Any, attr: str, default: int) -> int:
    try:
        value = int(getattr(user, attr, None))
    except (TypeError, ValueError):
        return default
    return value if value > 0 else default


def build_stats_context(stats: UserStats, name: str | None = None) -> str:
    """Факты о задачах и финансах пользователя для промпта LLM."""
    lines: list[str] = []
    who = (name or "").strip()
    if who:
        lines.append(f"Имя пользователя: {who}")
    lines.append(f"Сегодня: {datetime.now(UTC).strftime('%d.%m.%Y')}")
    if stats.total == 0:
        lines.append("Задач нет вообще.")
    else:
        lines.append(
            f"Задач: всего {stats.total}, открытых {stats.open}, "
            f"выполненных {stats.done}, просроченных {stats.overdue}."
        )
        if stats.overdue_titles:
            lines.append(
                "Просроченные задачи: " + _join_titles(stats.overdue_titles, 5)
            )
        if stats.open_titles:
            lines.append("Открытые задачи: " + _join_titles(stats.open_titles, 5))
    if stats.finance_count == 0:
        lines.append("Финансовых операций нет.")
    else:
        lines.append(
            f"Финансы: доходы {_money(stats.income)} ({stats.income_count} опер.), "
            f"расходы {_money(stats.expense)} ({stats.expense_count} опер.), "
            f"баланс {_money(stats.balance)}."
        )
    return "\n".join(lines)


def build_stimul_user_prompt(stats: UserStats, name: str | None = None) -> str:
    return (
        "Данные о делах и финансах пользователя:\n"
        f"{build_stats_context(stats, name)}\n\n"
        "Произнеси монолог дворецкого перед принцем: 1–3 абзаца, во втором "
        "абзаце — задачи и финансы. Не повторяй шаблонные фразы."
    )


def build_advice_user_prompt(stats: UserStats, name: str | None = None) -> str:
    return (
        "Данные пользователя:\n"
        f"{build_stats_context(stats, name)}\n\n"
        "Дай беспристрастный коучинговый разбор и конкретные советы, которые "
        "реально повысят эффективность."
    )


def build_stimul_text(stats: UserStats, name: str | None = None) -> str:
    """Fallback «Дать пинка»: дворецкий отчитывает принца (3 абзаца)."""
    who = (name or "").strip()
    address = f"Ваше Высочество, {who}" if who else "Ваше Высочество"
    seed = (
        stats.total * 7
        + stats.done * 3
        + stats.overdue * 5
        + stats.finance_count * 2
        + int(stats.balance)
    ) % 100000

    if stats.total == 0 and stats.finance_count == 0:
        intro = _pick(
            [
                (
                    f"{address}, позвольте доложить: вверенный вам портал пуст, "
                    "как бальная зала перед приёмом. Ни единой задачи, ни "
                    "единой записи о деньгах — одна лишь пустота, от которой у "
                    "меня, признаться, начинается мигрень."
                ),
                (
                    f"{address}, осмелюсь заметить: дела ваши пребывают в "
                    "совершенной пустоте. Право, даже у садовника больше "
                    "порядка в записях, чем у вас в делах."
                ),
            ],
            seed,
        )
    else:
        intro = _pick(
            [
                (
                    f"{address}, позвольте отчитаться о положении дел в ваших "
                    "владениях — и, увы, отчёт мой не льстит."
                ),
                (
                    f"{address}, я взял на себя смелость заглянуть в ваши "
                    "бумаги. Признаться, зрелище это требует крепкого чая и "
                    "изрядного терпения."
                ),
                (
                    f"{address}, к моему глубочайшему сожалению, дела ваши "
                    "вновь требуют моего вмешательства."
                ),
            ],
            seed,
        )

    if stats.total == 0:
        tasks_sentence = (
            "Задач — ноль: ни единой строки, ни единого поручения. Даже "
            "записать, что надлежит сделать, вы не соизволили."
        )
    elif stats.overdue:
        titles = _join_titles(stats.overdue_titles)
        tasks_sentence = (
            f"Из {stats.total} дел открыто {stats.open}, закрыто {stats.done}, "
            f"а {stats.overdue} безнадёжно просрочено — среди них {titles}. Это, "
            "смею заметить, не «сроки поджимают», а вы поджимаете сроки."
        )
    elif stats.open == 0:
        tasks_sentence = (
            f"Из {stats.total} дел закрыто {stats.done}, открытых не осталось — "
            "подозрительно, но похвально. Впрочем, почивать на лаврах рано: "
            "план сам себя не исполнит."
        )
    elif stats.open >= 5:
        tasks_sentence = (
            f"Открытых задач — {stats.open}: вы копите их, как фамильные долги. "
            "Извольте разобраться с приоритетами и закрыть хотя бы три за "
            "сегодня."
        )
    else:
        titles = _join_titles(stats.open_titles)
        suffix = f" В работе: {titles}." if titles else ""
        tasks_sentence = (
            f"Из {stats.total} дел открыто {stats.open}, закрыто {stats.done}."
            f"{suffix} Не стойте над списком — берите и исполняйте."
        )

    if stats.finance_count == 0:
        finance_sentence = (
            "По финансам — тишина: ни дохода, ни расхода. Либо вы ничего не "
            "тратите (в чём я сильно сомневаюсь), либо не изволите вести счёт. "
            "Деньги, Ваше Высочество, любят учёт, а не догадки."
        )
    else:
        fin = (
            f"Казна ваша такова: доходы {_money(stats.income)}, расходы "
            f"{_money(stats.expense)}, баланс {_money(stats.balance)}."
        )
        if stats.balance < 0:
            finance_sentence = (
                fin + f" Вы в минусе на {_money(abs(stats.balance))}. Расходы "
                "едят больше, чем приходит; урежьте лишнее и поищите доход, "
                "иначе дыра сия поглотит вас вместе с амбициями."
            )
        elif stats.income_count == 0:
            finance_sentence = (
                fin + " Одни расходы, ни одного дохода. Это не хозяйство, а "
                "благотворительность наоборот. Пора уже что-то зарабатывать."
            )
        elif stats.expense > stats.income * 0.8:
            finance_sentence = (
                fin + " Почти всё съедают расходы. Затяните пояс и выбросьте "
                "лишнее из списка трат — балансу надлежит дышать, а не "
                "задыхаться."
            )
        else:
            finance_sentence = (
                fin + " Баланс положительный — уже неплохо. Но не почивайте на "
                "лаврах: закрепите результат, иначе всё растает."
            )

    if stats.total == 0 and stats.finance_count == 0:
        final = (
            "Пустой портал — это не «пока ничего не произошло», а ваше "
            "бездействие в чистом виде. Соизвольте открыть бота, наговорить "
            "задач и записать деньги — и чтобы через час здесь было на что "
            "взглянуть. Я проверю."
        )
    elif stats.overdue or stats.balance < 0:
        final = _pick(
            [
                (
                    "Итог прост: бездействие — тоже выбор, только с дурными "
                    "последствиями. Приведите в порядок дела и деньги. Я в "
                    "вас верю, но проверю — и не заставляйте меня повторять."
                ),
                (
                    "Позвольте дать совет от чистого сердца: разберите завалы "
                    "в делах и казне, пока они не разобрались с вами. Я всё "
                    "вижу и ждать не намерен."
                ),
            ],
            seed,
        )
    else:
        final = _pick(
            [
                (
                    "Не расслабляйтесь: держите планку, не срывайте сроки и "
                    "считайте деньги. Успех — это скучная последовательность "
                    "верных решений изо дня в день. Ступайте работать."
                ),
                (
                    "Продолжайте в том же духе, но без самодовольства: "
                    "порядок требует ежедневного присмотра. Я буду рядом."
                ),
            ],
            seed,
        )

    return "\n\n".join([intro, tasks_sentence + " " + finance_sentence, final])


def build_advice_text(stats: UserStats, name: str | None = None) -> str:
    """Fallback «Дать совет»: разбор от личного коуча-тренера."""
    who = (name or "").strip()
    prefix = f"{who}, " if who else ""
    parts: list[str] = []

    if stats.total == 0 and stats.finance_count == 0:
        parts.append(
            f"{prefix}начнём с честной картины: задач и финансовых записей "
            "пока нет, поэтому оценивать нечего — но это и есть точка старта. "
            "Пустой список — не приговор, а отсутствие опоры, которую пора "
            "создать."
        )
    else:
        parts.append(
            f"{prefix}вот беспристрастный взгляд со стороны: в работе "
            f"{stats.open} из {stats.total} задач, просрочено {stats.overdue}, "
            f"баланс {_money(stats.balance)}. Ниже — что с этим делать."
        )

    if stats.total == 0:
        parts.append(
            "Задачи. Начните с 3–5 конкретных дел на ближайшие дни: выберите "
            "одно главное дело дня, разбейте его на шаги по 30–60 минут и "
            "зафиксируйте срок. Добавьте бытовые задачи (спорт, документы, "
            "звонки) и одну задачу развития — так появится ритм."
        )
    elif stats.overdue:
        titles = _join_titles(stats.overdue_titles)
        parts.append(
            f"Задачи. Сначала разгребите просрочку ({titles}): перенесите срок "
            "на реальную дату или закройте задачу в ближайшие 24 часа. Затем "
            "ограничьте список открытых задач тремя приоритетами и не берите "
            "новое, пока не закрыто главное."
        )
    elif stats.open >= 5:
        parts.append(
            f"Задачи. У вас {stats.open} открытых задач — это не список дел, а "
            "склад. Выберите три самые важные, остальные отложите или "
            "удалите. Закройте хотя бы одну задачу сегодня, чтобы вернуть "
            "ощущение движения."
        )
    elif stats.open == 0:
        parts.append(
            "Задачи. Всё закрыто — хороший момент поднять планку: запланируйте "
            "следующий значимый результат на неделю и разбейте его на "
            "конкретные шаги с датами."
        )
    else:
        parts.append(
            f"Задачи. В работе {stats.open} — держите фокус на одной задаче за "
            "раз и назначайте срок каждой. В конце дня фиксируйте, что "
            "сделано, чтобы видеть прогресс."
        )

    if stats.finance_count == 0:
        parts.append(
            "Финансы. Начните фиксировать каждый доход и расход — хотя бы "
            "простым списком. Через неделю посчитайте суммы по категориям и "
            "выделите 2–3 статьи, где можно сократить траты без потери "
            "качества."
        )
    elif stats.balance < 0:
        parts.append(
            f"Финансы. Баланс отрицательный ({_money(stats.balance)}). "
            "Заморозьте необязательные расходы на 7 дней, составьте список "
            "обязательных платежей и найдите один источник дополнительного "
            "дохода или способ сократить крупнейшую статью расходов."
        )
    elif stats.income_count == 0:
        parts.append(
            "Финансы. Расходы есть, а доходов в учёте нет — исправьте это: "
            "зафиксируйте все поступления и сравните с расходами. Без "
            "полной картины решений по деньгам принимать нельзя."
        )
    elif stats.expense > stats.income * 0.8:
        parts.append(
            "Финансы. Расходы съедают почти весь доход. Введите правило "
            "откладывать 10–20% сразу при поступлении денег и пересмотрите "
            "две самые крупные категории расходов."
        )
    else:
        parts.append(
            f"Финансы. Баланс положительный ({_money(stats.balance)}) — "
            "закрепите привычку откладывать часть дохода и заведите резерв на "
            "2–3 месяца обязательных расходов."
        )

    parts.append(
        "Один шаг сегодня важнее десяти планов на будущее. Выберите одно "
        "действие из списка выше, сделайте его в ближайший час и отметьте "
        "результат — завтра повторите."
    )
    return "\n\n".join(parts)


async def generate_stimul(
    session: AsyncSession,
    user: Any,
    llm: LLMClient | None = None,
) -> str:
    """«Дать пинка»: LLM (дворецкий) с fallback на детерминированный текст."""
    stats = await collect_user_stats(session, user.id)
    max_chars = _user_max_chars(user, "stimul_max_chars", DEFAULT_STIMUL_MAX_CHARS)
    fallback = _truncate_chars(build_stimul_text(stats, user.display_name), max_chars)
    if llm is None:
        return fallback
    system_prompt = _user_prompt(user, "stimul_prompt", STIMUL_SYSTEM_PROMPT)
    user_prompt = (
        build_stimul_user_prompt(stats, user.display_name)
        + f"\n\nОграничение: ответ не длиннее {max_chars} символов."
    )
    try:
        raw = await llm.generate(
            system_prompt,
            user_prompt,
            temperature=0.95,
        )
    except LLMError as exc:
        logger.warning("stimul stage=llm_failed error=%s", type(exc).__name__)
        return fallback
    except Exception as exc:  # noqa: BLE001
        logger.warning("stimul stage=llm_error error=%s", type(exc).__name__)
        return fallback
    text = _truncate_chars(_clean_generated(raw, max_paragraphs=3), max_chars)
    return text or fallback


async def generate_advice(
    session: AsyncSession,
    user: Any,
    llm: LLMClient | None = None,
) -> str:
    """«Дать совет»: LLM (коуч-тренер) с fallback на детерминированный текст."""
    stats = await collect_user_stats(session, user.id)
    max_chars = _user_max_chars(user, "advice_max_chars", DEFAULT_ADVICE_MAX_CHARS)
    fallback = _truncate_chars(build_advice_text(stats, user.display_name), max_chars)
    if llm is None:
        return fallback
    system_prompt = _user_prompt(user, "advice_prompt", ADVICE_SYSTEM_PROMPT)
    user_prompt = (
        build_advice_user_prompt(stats, user.display_name)
        + f"\n\nОграничение: ответ не длиннее {max_chars} символов."
    )
    try:
        raw = await llm.generate(
            system_prompt,
            user_prompt,
            temperature=0.7,
        )
    except LLMError as exc:
        logger.warning("advice stage=llm_failed error=%s", type(exc).__name__)
        return fallback
    except Exception as exc:  # noqa: BLE001
        logger.warning("advice stage=llm_error error=%s", type(exc).__name__)
        return fallback
    text = _truncate_chars(_clean_generated(raw, max_paragraphs=5), max_chars)
    return text or fallback
