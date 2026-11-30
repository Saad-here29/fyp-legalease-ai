"""Simulator-specific errors. They subclass AppException, so the app's
handler returns the usual {error: {code, message, hint}} body."""

from app.core.exceptions import AppException


class SimulatorBusy(AppException):
    """The AI service is rate-limited, down, or returned nothing usable."""

    status_code = 503
    code = "simulator_busy"
    message = "The simulator is busy right now."
    hint = "Wait about a minute and send your answer again. Nothing you said was lost."


class SessionEnded(AppException):
    status_code = 409
    code = "session_ended"
    message = "This session has already ended."
    hint = "Open the feedback report, or start a new session."


class SessionActive(AppException):
    status_code = 409
    code = "session_active"
    message = "This session is still running."
    hint = "End the session first to get its feedback report."


class TimeLimitReached(AppException):
    status_code = 409
    code = "time_limit_reached"
    message = "Time is up."
    hint = "End the session to get your feedback."


class FeedbackInvalid(AppException):
    status_code = 502
    code = "feedback_invalid"
    message = "The feedback could not be read."
    hint = "Open the report again to retry. The session is saved."
