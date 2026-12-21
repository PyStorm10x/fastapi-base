from typing import Any

from pydantic import BaseModel

from services.extraction_templates import (
    CrmActivityExtraction,
    FieldReportExtraction,
    FinanceExtraction,
    FinanceItem,
    ShiftHandoverExtraction,
    TaskExtraction,
    TaskFinanceExtraction,
)

NOT_RECOGNIZED_TITLE = "Не удалось распознать задачу"


def _summary_field_report(extraction: FieldReportExtraction) -> str:
    totals: dict[str, float] = {}
    for expense in extraction.expenses:
        totals[expense.currency] = totals.get(expense.currency, 0.0) + expense.amount
    parts: list[str] = []
    if extraction.expenses:
        amounts = ", ".join(
            f"{total:g} {currency}" for currency, total in totals.items()
        )
        parts.append(f"Расходы: {len(extraction.expenses)} на {amounts}")
    else:
        parts.append("Расходы: 0")
    parts.append(f"Инциденты: {len(extraction.incidents)}")
    return "; ".join(parts)


def _map_task(extraction: TaskExtraction) -> dict[str, Any]:
    return {
        "title": extraction.title,
        "description": extraction.description,
        "due_at": extraction.due_at,
        "assignee": extraction.assignee,
    }


def _map_crm_activity(
    extraction: CrmActivityExtraction,
) -> dict[str, Any]:
    title = extraction.next_action.strip()
    if not title:
        title = f"CRM: {extraction.company_name}"
    return {
        "title": title,
        "description": extraction.raw_notes,
        "due_at": extraction.next_action_date,
        "assignee": extraction.contact_person,
    }


def _map_field_report(
    extraction: FieldReportExtraction,
) -> dict[str, Any]:
    report_types = ", ".join(extraction.report_type) or "без типа"
    return {
        "title": f"Отчёт: {report_types}",
        "description": _summary_field_report(extraction),
        "due_at": None,
        "assignee": None,
    }


def _map_shift_handover(
    extraction: ShiftHandoverExtraction,
) -> dict[str, Any]:
    description = extraction.next_shift_recommendations
    if not description:
        issues = extraction.equipment_issues + extraction.safety_incidents
        description = "; ".join(issues) or "Смена без замечаний"
    return {
        "title": f"Смена: {extraction.shift_status}",
        "description": description,
        "due_at": None,
        "assignee": None,
    }


def _format_amount(amount: float) -> str:
    return f"{amount:g}"


def _pluralize_operations(count: int) -> str:
    if count % 10 == 1 and count % 100 != 11:
        return "операция"
    if 2 <= count % 10 <= 4 and not 12 <= count % 100 <= 14:
        return "операции"
    return "операций"


def _finance_title_single(item: FinanceItem) -> str:
    label = "Доход" if item.entry_type == "income" else "Расход"
    return f"{label}: {_format_amount(item.amount)} {item.currency}"


def _finance_item_summary(item: FinanceItem) -> str:
    summary = _finance_title_single(item)
    details = [detail for detail in (item.vendor, item.category) if detail]
    if details:
        summary += f" ({', '.join(details)})"
    return summary


def _map_finance(extraction: FinanceExtraction) -> dict[str, Any]:
    items = extraction.items
    if not items:
        title = "Финансы: 0 операций"
        description = extraction.raw_notes
    elif len(items) == 1:
        title = _finance_title_single(items[0])
        description = _finance_item_summary(items[0])
    else:
        title = f"Финансы: {len(items)} {_pluralize_operations(len(items))}"
        description = "; ".join(_finance_item_summary(item) for item in items)
    return {
        "title": title,
        "description": description,
        "due_at": None,
        "assignee": None,
    }


def _map_task_finance(extraction: Any) -> dict[str, Any]:
    # Устойчивость к старым/упрощённым LLM-клиентам (и тестам), которые
    # вернули модель одного из объединённых шаблонов.
    if isinstance(extraction, TaskExtraction):
        fields = _map_task(extraction)
        fields["template_type"] = "task"
        fields["finance_title"] = None
        return fields
    if isinstance(extraction, FinanceExtraction):
        fields = _map_finance(extraction)
        fields["template_type"] = "finance"
        fields["finance_title"] = fields["title"]
        return fields
    if not isinstance(extraction, TaskFinanceExtraction):
        raise TypeError(f"Unsupported extraction model: {type(extraction).__name__}")

    finance_fields: dict[str, Any] | None = None
    if extraction.items:
        finance_fields = _map_finance(
            FinanceExtraction(items=extraction.items, raw_notes=extraction.raw_notes)
        )

    title = (extraction.title or "").strip()
    if title and title != NOT_RECOGNIZED_TITLE:
        description = extraction.description
        if not description and finance_fields:
            description = finance_fields["description"]
        if not description:
            description = extraction.raw_notes
        return {
            "title": title,
            "description": description,
            "due_at": extraction.due_at,
            "assignee": extraction.assignee,
            "template_type": "task_finance",
            "finance_title": finance_fields["title"] if finance_fields else None,
        }

    if finance_fields:
        finance_fields["template_type"] = "finance"
        finance_fields["finance_title"] = finance_fields["title"]
        return finance_fields

    return {
        "title": NOT_RECOGNIZED_TITLE,
        "description": extraction.raw_notes,
        "due_at": None,
        "assignee": None,
        "template_type": "task_finance",
        "finance_title": None,
    }


_MAPPERS: dict[str, Any] = {
    "task_finance": _map_task_finance,
    "task": _map_task,
    "crm_activity": _map_crm_activity,
    "field_report": _map_field_report,
    "shift_handover": _map_shift_handover,
    "finance": _map_finance,
}


def map_to_task_fields(extraction: BaseModel, template_name: str) -> dict[str, Any]:
    mapper = _MAPPERS.get(template_name)
    if mapper is None:
        available = ", ".join(sorted(_MAPPERS))
        raise ValueError(
            f"Unknown extraction template: {template_name!r}. Available: {available}"
        )
    return mapper(extraction)
