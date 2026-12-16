"""Errors a task handler may raise. Messages must be written by us, never copied from input."""


class TaskError(Exception):
    """Base for failures a handler reports deliberately."""


class RetryableTaskError(TaskError):
    """The attempt failed but another attempt may succeed."""


class PermanentTaskError(TaskError):
    """No further attempt can succeed."""


class AttemptCancelled(Exception):
    """The handler stopped early because its cancel event was set."""
