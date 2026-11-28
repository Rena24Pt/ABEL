"""Reminder tools: ``add_reminder`` and ``cancel_reminder`` ask first; ``list_reminders`` reads.

The model gives the time as plain fields (a clock time, optionally a date, or a number of
minutes from now), never as free text, and the tool works out the moment. The confirmation
shows the reminder and the exact day and time, so a wrong guess about "tomorrow" is visible
before anything is scheduled.
"""

from __future__ import annotations

from datetime import date as date_type
from datetime import datetime, timedelta

from pydantic import BaseModel, ConfigDict, Field

from kiri_core.reminders import Reminders
from kiri_core.tools.base import PermissionLevel, Tool, ToolError, ToolResult

MAX_AHEAD = timedelta(days=366)


def _clean(text: str) -> str:
    """One plain line: control characters removed, whitespace collapsed."""
    kept = "".join(c if c not in "\n\r\t" else " " for c in text if c in "\n\r\t" or (ord(c) >= 0x20 and ord(c) != 0x7F and not 0x80 <= ord(c) <= 0x9F))
    return " ".join(kept.split())


def _in(delta: timedelta) -> str:
    minutes = int(delta.total_seconds() // 60)
    days, rest = divmod(minutes, 1440)
    hours, mins = divmod(rest, 60)
    parts = [f"{days} d" if days else "", f"{hours} h" if hours else "", f"{mins} min" if mins or not (days or hours) else ""]
    return "in " + " ".join(p for p in parts if p)


class AddReminderParams(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    text: str = Field(min_length=1, max_length=300, description="What to remind the user of, e.g. 'Call the dentist'.")
    time: str = Field(default="", pattern=r"^$|^\d{1,2}:\d{2}$", description="Clock time, 24-hour, e.g. '18:00'. Leave empty when using in_minutes.")
    date: str = Field(default="", pattern=r"^$|^\d{4}-\d{2}-\d{2}$", description="Optional date as YYYY-MM-DD. Empty: the next time that clock time comes (today or tomorrow).")
    in_minutes: int = Field(default=0, ge=0, le=60 * 24 * 31, description="Alternative to time: remind this many minutes from now, e.g. 20.")


class AddReminder(Tool):
    """Set a reminder: at the given time the user gets a desktop notification, even if the PC was off or
    restarted in between. The user is shown the reminder and the exact day and time, and asked for a yes
    first, so call this straight away when asked to remind them of something. Give either a clock time
    (and a date if it is not today or tomorrow) or a number of minutes from now.
    """

    name = "add_reminder"
    level = PermissionLevel.CHANGE
    Params = AddReminderParams

    def __init__(self, reminders: Reminders) -> None:
        self.reminders = reminders

    def describe(self, params: AddReminderParams) -> tuple[str, list[tuple[str, str]]]:
        text, due = self._plan(params)
        now = self.reminders.clock()
        return "Set this reminder?", [("Reminder", text), ("When", f"{due:%A %d %B %Y, %H:%M} ({_in(due - now)})")]

    def run(self, params: AddReminderParams) -> ToolResult:
        text, due = self._plan(params)
        reminder = self.reminders.add(text, due)
        return ToolResult(data={"id": reminder.id, "due": f"{due:%Y-%m-%d %H:%M}", "text": text},
                          audit={"id": reminder.id, "due": due.isoformat()})  # fmt: skip

    def _plan(self, params: AddReminderParams) -> tuple[str, datetime]:
        bad = lambda why: ToolError("invalid_arguments", why)  # noqa: E731
        text = _clean(params.text)
        if not text:
            raise bad("The reminder has no text.")
        now = self.reminders.clock()
        if params.in_minutes and (params.time or params.date):
            raise bad("Give either a clock time or in_minutes, not both.")
        if params.in_minutes:
            due = (now + timedelta(minutes=params.in_minutes)).replace(second=0, microsecond=0) + timedelta(minutes=1)
        elif params.time:
            try:
                hour, minute = (int(part) for part in params.time.split(":"))
                day = date_type.fromisoformat(params.date) if params.date else now.date()
                due = datetime(day.year, day.month, day.day, hour, minute)
            except ValueError:
                raise bad("That is not a valid time or date.") from None
            if not params.date and due <= now:
                due += timedelta(days=1)  # that clock time already passed today
        else:
            raise bad("A reminder needs a time: a clock time such as '18:00', or in_minutes.")
        if due <= now:
            raise bad("That moment is already in the past.")
        if due - now > MAX_AHEAD:
            raise bad("That is more than a year away.")
        return text, due


class NoParams(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class ListReminders(Tool):
    """List the reminders that are set, soonest first, with their ids (needed to cancel one)."""

    name = "list_reminders"
    level = PermissionLevel.READ
    Params = NoParams

    def __init__(self, reminders: Reminders) -> None:
        self.reminders = reminders

    def run(self, params: NoParams) -> ToolResult:
        now = self.reminders.clock()
        items = [{"id": r.id, "text": r.text, "due": f"{r.due:%Y-%m-%d %H:%M}", "overdue": r.due < now}
                 for r in self.reminders.list()[:50]]  # fmt: skip
        return ToolResult(data={"reminders": items}, audit={"reminders": len(items)})


class CancelReminderParams(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    id: str = Field(pattern=r"^[0-9a-f]{12}$", description="The reminder's id, from list_reminders.")


class CancelReminder(Tool):
    """Cancel a reminder by its id (see list_reminders). The user is asked for a yes first."""

    name = "cancel_reminder"
    level = PermissionLevel.CHANGE
    Params = CancelReminderParams

    def __init__(self, reminders: Reminders) -> None:
        self.reminders = reminders

    def describe(self, params: CancelReminderParams) -> tuple[str, list[tuple[str, str]]]:
        reminder = self.reminders.get(params.id)
        return "Cancel this reminder?", [("Reminder", reminder.text), ("Was due", f"{reminder.due:%A %d %B %Y, %H:%M}")]

    def run(self, params: CancelReminderParams) -> ToolResult:
        reminder = self.reminders.cancel(params.id)
        return ToolResult(data={"cancelled": reminder.id, "text": reminder.text}, audit={"id": reminder.id})
