"""Notifications router: /notifications/* (every signed-in role).

List my notifications, count the unread ones (the bell), mark one or all read.
A user only ever sees and changes their own rows; another user's id is a 404."""

import uuid

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.middlewares.auth import CurrentUser
from app.schemas.notifications import MarkedRead, NotificationRead, UnreadCount
from app.services.notification_service import NotificationService

router = APIRouter()


@router.get("", response_model=list[NotificationRead], summary="My notifications, newest first")
def list_notifications(user: CurrentUser, db: Session = Depends(get_db),
                       unread_only: bool = Query(False), limit: int = Query(20, ge=1, le=100)):
    """List the current user's notifications, newest first."""
    return NotificationService(db).list(user, unread_only=unread_only, limit=limit)


@router.get("/unread-count", response_model=UnreadCount, summary="How many of my notifications are unread (the bell)")
def unread_count(user: CurrentUser, db: Session = Depends(get_db)):
    """Return how many of the current user's notifications are unread."""
    return UnreadCount(unread=NotificationService(db).unread_count(user))


@router.post("/read-all", response_model=MarkedRead, summary="Mark all my notifications read")
def mark_all_read(user: CurrentUser, db: Session = Depends(get_db)):
    """Mark all of the current user's notifications as read."""
    return MarkedRead(marked=NotificationService(db).mark_all_read(user))


@router.post("/{notification_id}/read", response_model=NotificationRead, summary="Mark one of my notifications read")
def mark_read(notification_id: uuid.UUID, user: CurrentUser, db: Session = Depends(get_db)):
    """Mark one of the current user's notifications as read."""
    return NotificationService(db).mark_read(notification_id, user)
