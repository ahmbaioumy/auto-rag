"""Small neutral module: the error classes for a stopped (deadline / cancelled) request. No model, SQL or network code here, so
any engine module can raise or catch them without importing the model adapter. model_adapter re-exports the same class objects."""

from __future__ import annotations


class ModelAdapterError(RuntimeError):
    """Raised when loopback, offline, checksum, timeout, backlog, or schema checks fail."""


class ModelEmptyAnswerError(ModelAdapterError):
    """The model server replied without any answer content; the admin page shows this text."""

    message_id = "UI-ADMIN-MODEL-EMPTY-CONTENT"


class ModelStoppedError(ModelAdapterError):
    """The caller's deadline passed or the caller cancelled; carries the catalogue message ID, never an answer."""

    message_id = ""


class ModelDeadlineError(ModelStoppedError):
    """conversation.max_answer_sec (end-to-end budget) ran out: MSG-OFF-05, no partial answer."""

    message_id = "MSG-OFF-05"


class ModelCancelledError(ModelStoppedError):
    """The caller cancelled the request: MSG-SEC-05, never reported as a completed answer."""

    message_id = "MSG-SEC-05"
