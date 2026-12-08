"""The daily hearing-reminder job (Phase 4B).

Runs inside the API process once a day at NOTIFICATION_JOB_HOUR_UTC (when NOTIFICATION_JOB_ENABLED), and can
be run by hand or from cron:

    python -m app.jobs.hearing_reminders

Each reminder has a dedupe key, so running it twice in a day, or in two workers, sends nothing twice."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

from app.core.config import settings
from app.core.logging import logger
from app.db.session import SessionLocal
from app.services.notification_service import NotificationService


def run_once() -> int:
    """Run the hearing-reminder sweep once in its own DB session. Returns the count sent."""
    with SessionLocal() as db:
        return NotificationService(db).run_hearing_reminders()


def seconds_until_next_run(now: datetime | None = None, hour_utc: int | None = None) -> float:
    """Seconds until the next run at `hour_utc` (default settings.NOTIFICATION_JOB_HOUR_UTC),
    rolling over to tomorrow if that hour has already passed today."""
    now = now or datetime.now(UTC)
    hour = settings.NOTIFICATION_JOB_HOUR_UTC if hour_utc is None else hour_utc
    nxt = now.replace(hour=hour, minute=0, second=0, microsecond=0)
    if nxt <= now:
        nxt += timedelta(days=1)
    return (nxt - now).total_seconds()


async def daily_loop() -> None:
    """Sleep until the next run time, run the job in a worker thread, repeat. Cancelled at shutdown."""
    while True:
        await asyncio.sleep(seconds_until_next_run())
        try:
            await asyncio.to_thread(run_once)
        except Exception as e:  # noqa: BLE001  (a failed run must not stop tomorrow's)
            logger.error(f"Hearing reminders failed: {type(e).__name__}: {e}")


if __name__ == "__main__":
    print(f"Hearing reminders created: {run_once()}")
