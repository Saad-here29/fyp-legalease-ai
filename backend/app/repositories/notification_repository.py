"""Notification repository: every query on the notifications table."""

import uuid
from datetime import UTC, datetime

from sqlalchemy import func, select, update

from app.models.notification import Notification
from app.repositories.base import BaseRepository


class NotificationRepository(BaseRepository[Notification]):
    """Queries over the notifications table, scoped to a single user per call."""

    model = Notification

    def list_for_user(self, user_id: uuid.UUID, *, unread_only: bool = False, limit: int = 20) -> list[Notification]:
        """This user's notifications, newest first, optionally unread only."""
        stmt = select(Notification).where(Notification.user_id == user_id)
        if unread_only:
            stmt = stmt.where(Notification.read_at.is_(None))
        stmt = stmt.order_by(Notification.created_at.desc(), Notification.id).limit(limit)
        return list(self.db.execute(stmt).scalars().all())

    def count_unread(self, user_id: uuid.UUID) -> int:
        """Count of this user's unread notifications."""
        stmt = select(func.count()).select_from(Notification).where(
            Notification.user_id == user_id, Notification.read_at.is_(None))
        return self.db.execute(stmt).scalar_one()

    def get_for_user(self, notification_id: uuid.UUID, user_id: uuid.UUID) -> Notification | None:
        """Fetch a notification only if it belongs to this user; None otherwise (including not found)."""
        n = self.db.get(Notification, notification_id)
        return n if n is not None and n.user_id == user_id else None

    def mark_all_read(self, user_id: uuid.UUID) -> int:
        """Mark all of this user's unread notifications read. Returns the row count updated."""
        stmt = (update(Notification)
                .where(Notification.user_id == user_id, Notification.read_at.is_(None))
                .values(read_at=datetime.now(UTC)))
        return self.db.execute(stmt).rowcount or 0

    def key_exists(self, user_id: uuid.UUID, dedupe_key: str) -> bool:
        """Whether a notification with this dedupe_key already exists for this user."""
        stmt = select(Notification.id).where(Notification.user_id == user_id, Notification.dedupe_key == dedupe_key)
        return self.db.execute(stmt).first() is not None
