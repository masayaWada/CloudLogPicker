"""Error codes and exception hierarchy.

Error codes are stable, language-neutral identifiers stored in SQLite/manifest and
mapped to localized messages in the UI. ``safe_message`` must never contain secrets,
account ids, resource names or log content (it may be written to diagnostics).
"""

from __future__ import annotations

from enum import StrEnum


class ErrorCode(StrEnum):
    UNKNOWN = "UNKNOWN"
    CLI_NOT_FOUND = "CLI_NOT_FOUND"
    CLI_TOO_OLD = "CLI_TOO_OLD"
    AUTH_REQUIRED = "AUTH_REQUIRED"
    AUTH_EXPIRED = "AUTH_EXPIRED"
    ACCOUNT_MISMATCH = "ACCOUNT_MISMATCH"
    ACCESS_DENIED = "ACCESS_DENIED"
    NOT_FOUND = "NOT_FOUND"
    THROTTLED = "THROTTLED"
    TRANSIENT = "TRANSIENT"
    INVALID_INPUT = "INVALID_INPUT"
    UNSUPPORTED_DESTINATION = "UNSUPPORTED_DESTINATION"
    SUBSCRIPTION_MISMATCH = "SUBSCRIPTION_MISMATCH"
    DISK_FULL = "DISK_FULL"
    INSUFFICIENT_CAPACITY = "INSUFFICIENT_CAPACITY"
    SOURCE_CHANGED = "SOURCE_CHANGED"
    SIZE_MISMATCH = "SIZE_MISMATCH"
    CHECKSUM_MISMATCH = "CHECKSUM_MISMATCH"
    PARSE_ERROR = "PARSE_ERROR"
    SCHEMA_MISMATCH = "SCHEMA_MISMATCH"
    MISSING_TIME_FIELD = "MISSING_TIME_FIELD"
    UNSAFE_PATH = "UNSAFE_PATH"
    OUTPUT_EXISTS = "OUTPUT_EXISTS"
    CANCELED = "CANCELED"
    SOURCE_STILL_CHANGING = "SOURCE_STILL_CHANGING"
    EXCEL_EXPORT_FAILED = "EXCEL_EXPORT_FAILED"
    WORKSPACE_DELETE_FAILED = "WORKSPACE_DELETE_FAILED"


#: Errors for which automatic retry with backoff is appropriate.
RETRYABLE = frozenset({ErrorCode.THROTTLED, ErrorCode.TRANSIENT})


class CloudLogPickerError(Exception):
    """Base error carrying a stable code and a sanitized message."""

    code: ErrorCode = ErrorCode.UNKNOWN

    def __init__(self, safe_message: str = "", *, code: ErrorCode | None = None) -> None:
        super().__init__(safe_message)
        if code is not None:
            self.code = code
        self.safe_message = safe_message

    @property
    def retryable(self) -> bool:
        return self.code in RETRYABLE


class AuthError(CloudLogPickerError):
    code = ErrorCode.AUTH_REQUIRED


class AccessDeniedError(CloudLogPickerError):
    code = ErrorCode.ACCESS_DENIED


class NotFoundError(CloudLogPickerError):
    code = ErrorCode.NOT_FOUND


class TransientError(CloudLogPickerError):
    code = ErrorCode.TRANSIENT


class ValidationError(CloudLogPickerError):
    code = ErrorCode.INVALID_INPUT


class SourceChangedError(CloudLogPickerError):
    code = ErrorCode.SOURCE_CHANGED


class DiskFullError(CloudLogPickerError):
    code = ErrorCode.DISK_FULL


class UnsafePathError(CloudLogPickerError):
    code = ErrorCode.UNSAFE_PATH


class WorkspaceDeleteError(CloudLogPickerError):
    code = ErrorCode.WORKSPACE_DELETE_FAILED


class ProcessingError(CloudLogPickerError):
    code = ErrorCode.PARSE_ERROR


class CanceledError(CloudLogPickerError):
    code = ErrorCode.CANCELED
