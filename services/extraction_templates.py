from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, model_validator

DEFAULT_TEMPLATE = "task_finance"


class TaskExtraction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str
    description: str | None = None
    due_at: datetime | None = None
    assignee: str | None = None


class CrmActivityExtraction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    company_name: str
    contact_person: str | None = None
    next_action: str
    next_action_date: datetime | None = None
    deal_value: float | None = None
    sentiment: Literal["positive", "neutral", "negative"] | None = None
    raw_notes: str | None = None


class ExpenseItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    amount: float
    currency: str
    category: str | None = None
    vendor: str | None = None
    payment_method: Literal["cash", "card", "unknown"] | None = None
    object: str | None = None


class IncidentItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    description: str
    priority: Literal["low", "medium", "high"]
    assignee: str | None = None


class FieldReportExtraction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    report_type: list[Literal["expense", "incident", "other"]]
    expenses: list[ExpenseItem]
    incidents: list[IncidentItem]
    raw_notes: str | None = None


class ShiftHandoverExtraction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    shift_status: Literal["completed_ok", "completed_with_issues", "failed", "unknown"]
    equipment_issues: list[str] = []
    inventory_notes: str | None = None
    safety_incidents: list[str] = []
    next_shift_recommendations: str | None = None


class FinanceItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    entry_type: Literal["income", "expense"]
    amount: float
    currency: str = "RUB"
    category: str | None = None
    description: str | None = None
    occurred_at: datetime | None = None
    vendor: str | None = None
    payment_method: Literal["cash", "card", "transfer", "unknown"] | None = None


def _dedupe_finance_items(items: list[FinanceItem]) -> list[FinanceItem]:
    """Убирает точные дубли операций (LLM иногда повторяет строку чека)."""
    seen: set[tuple[Any, ...]] = set()
    unique: list[FinanceItem] = []
    for item in items:
        key = (
            item.entry_type,
            round(item.amount, 2),
            item.currency,
            item.category,
            item.vendor,
            item.occurred_at.date().isoformat() if item.occurred_at else None,
        )
        if key in seen:
            continue
        seen.add(key)
        unique.append(item)
    return unique


class FinanceExtraction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[FinanceItem]
    raw_notes: str | None = None

    @model_validator(mode="after")
    def dedupe_items(self) -> "FinanceExtraction":
        self.items = _dedupe_finance_items(self.items)
        return self


class TaskFinanceExtraction(BaseModel):
    """Объединённый шаблон: задача и финансовые операции в одном сообщении."""

    model_config = ConfigDict(extra="forbid")

    # Поля обязательны в JSON-схеме (strict-режим LLM), но могут быть null.
    title: str | None
    description: str | None
    due_at: datetime | None
    assignee: str | None
    items: list[FinanceItem] = []
    raw_notes: str | None = None

    @model_validator(mode="after")
    def dedupe_items(self) -> "TaskFinanceExtraction":
        self.items = _dedupe_finance_items(self.items)
        return self


@dataclass(frozen=True)
class ExtractionTemplate:
    name: str
    title_ru: str
    model_class: type[BaseModel]

    @property
    def json_schema(self) -> dict[str, Any]:
        return self.model_class.model_json_schema()


TEMPLATES: dict[str, ExtractionTemplate] = {
    "task_finance": ExtractionTemplate(
        name="task_finance",
        title_ru="Задачи и финансы",
        model_class=TaskFinanceExtraction,
    ),
    "task": ExtractionTemplate(
        name="task",
        title_ru="Задача",
        model_class=TaskExtraction,
    ),
    "crm_activity": ExtractionTemplate(
        name="crm_activity",
        title_ru="CRM-активность",
        model_class=CrmActivityExtraction,
    ),
    "field_report": ExtractionTemplate(
        name="field_report",
        title_ru="Полевой отчёт",
        model_class=FieldReportExtraction,
    ),
    "shift_handover": ExtractionTemplate(
        name="shift_handover",
        title_ru="Передача смены",
        model_class=ShiftHandoverExtraction,
    ),
    "finance": ExtractionTemplate(
        name="finance",
        title_ru="Финансы",
        model_class=FinanceExtraction,
    ),
}


def get_template(name: str) -> ExtractionTemplate:
    try:
        return TEMPLATES[name]
    except KeyError as exc:
        available = ", ".join(sorted(TEMPLATES))
        raise KeyError(
            f"Unknown extraction template: {name!r}. Available: {available}"
        ) from exc


# Шаблоны, которые показываются пользователю в настройках. «task» и
# «finance» оставлены в реестре для старых задач и миграции, но заменены
# объединённым «task_finance».
HIDDEN_TEMPLATE_NAMES = frozenset({"task", "finance"})


def list_templates() -> list[dict[str, Any]]:
    return [
        {
            "name": template.name,
            "title_ru": template.title_ru,
            "json_schema": template.json_schema,
        }
        for template in TEMPLATES.values()
    ]
