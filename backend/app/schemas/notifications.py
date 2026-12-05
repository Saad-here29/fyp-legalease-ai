"""Notification responses."""

import uuid
from datetime import datetime

from app.schemas.common import APIModel


class NotificationRead(APIModel):
    id: uuid.UUID
    kind: str
    title: str
    body: str
    case_id: uuid.UUID | None
    link: str | None
    read_at: datetime | None
    created_at: datetime


class UnreadCount(APIModel):
    unread: int


class MarkedRead(APIModel):
    marked: int
