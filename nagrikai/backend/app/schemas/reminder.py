from __future__ import annotations

from typing import Optional
from pydantic import BaseModel


class ReminderChannels(BaseModel):
    """How this reminder notifies the user; unset channels follow account preferences."""

    in_app: Optional[bool] = None
    email: Optional[bool] = None
    browser_push: Optional[bool] = None


class CreateReminderRequest(BaseModel):
    channels: Optional[ReminderChannels] = None
    analysis_id: Optional[str] = None
    date_index: Optional[int] = None
    title: str
    notes: Optional[str] = ""
    document_label: Optional[str] = "Government Document"
    deadline_date: str
    offset_type: Optional[str] = "one_day_before"
    custom_datetime: Optional[str] = None


class UpdateReminderRequest(BaseModel):
    title: Optional[str] = None
    notes: Optional[str] = None
    document_label: Optional[str] = None
    channels: Optional[ReminderChannels] = None
    deadline_date: Optional[str] = None
    offset_type: Optional[str] = None
    custom_datetime: Optional[str] = None
