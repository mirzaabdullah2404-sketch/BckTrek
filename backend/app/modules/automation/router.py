from fastapi import APIRouter, BackgroundTasks

from app.core.database import DbDep
from app.modules.automation import service
from app.modules.automation.schemas import (
    AutomationCommandRequest,
    AutomationCommandResponse,
    DueReminderItem,
    ReminderMarkSentItem,
    ReminderMarkSentResponse,
)
from app.modules.automation.service import AutomationSecretDep

router = APIRouter(prefix="/api/v1/automation", tags=["automation"])


@router.post("/commands/parse-and-execute", response_model=AutomationCommandResponse)
def parse_and_execute(
    payload: AutomationCommandRequest,
    background_tasks: BackgroundTasks,
    _secret: AutomationSecretDep,
    db: DbDep,
) -> AutomationCommandResponse:
    return service.parse_and_execute_command(
        db,
        payload,
        background_tasks=background_tasks,
    )


@router.get("/reminders/due", response_model=list[DueReminderItem])
def get_due_reminders(
    _secret: AutomationSecretDep,
) -> list[DueReminderItem]:
    return service.list_due_reminders()


@router.post("/reminders/mark-sent", response_model=ReminderMarkSentResponse)
def mark_reminders_sent(
    payload: ReminderMarkSentItem | list[ReminderMarkSentItem],
    _secret: AutomationSecretDep,
) -> ReminderMarkSentResponse:
    items = payload if isinstance(payload, list) else [payload]
    return service.mark_reminders_sent(items)
