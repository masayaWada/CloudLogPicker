from __future__ import annotations

from azure.core.exceptions import (
    ClientAuthenticationError,
    HttpResponseError,
    ResourceModifiedError,
    ResourceNotFoundError,
    ServiceRequestError,
    ServiceResponseError,
)

from cloudlogpicker.domain.errors import (
    AccessDeniedError,
    AuthError,
    CloudLogPickerError,
    ErrorCode,
    NotFoundError,
    SourceChangedError,
    TransientError,
)


def map_azure_error(exc: BaseException) -> CloudLogPickerError:
    if isinstance(exc, ClientAuthenticationError):
        return AuthError("azure authentication required", code=ErrorCode.AUTH_REQUIRED)
    if isinstance(exc, ResourceModifiedError):
        return SourceChangedError("blob changed (etag mismatch)")
    if isinstance(exc, ResourceNotFoundError):
        return NotFoundError("not found")
    if isinstance(exc, HttpResponseError):
        status = exc.status_code or 0
        if status == 412:
            return SourceChangedError("blob changed (precondition failed)")
        if status == 401:
            return AuthError("azure token rejected", code=ErrorCode.AUTH_EXPIRED)
        if status == 403:
            return AccessDeniedError("access denied (check Storage Blob Data Reader / Reader roles)")
        if status == 429:
            return TransientError("throttled", code=ErrorCode.THROTTLED)
        if status >= 500:
            return TransientError(f"server error {status}")
        return CloudLogPickerError(f"azure error {status}")
    if isinstance(exc, ServiceRequestError | ServiceResponseError):
        return TransientError("connection error")
    return CloudLogPickerError(type(exc).__name__)
