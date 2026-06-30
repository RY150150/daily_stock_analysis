"""Shared cancellation primitives for cooperative background tasks."""


class TaskCancelledError(RuntimeError):
    """Raised inside worker code when a queued task has been cancelled."""

