from __future__ import annotations

from botocore.exceptions import (
    BotoCoreError,
    ClientError,
    NoCredentialsError,
    ReadTimeoutError,
    TokenRetrievalError,
)
from botocore.exceptions import (
    ConnectionError as BotoConnectionError,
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

_AUTH = {
    "ExpiredToken",
    "ExpiredTokenException",
    "InvalidClientTokenId",
    "UnrecognizedClientException",
    "RequestExpired",
    "InvalidToken",
}
_DENIED = {
    "AccessDenied",
    "AccessDeniedException",
    "UnauthorizedOperation",
    "AllAccessDisabled",
    "WAFAccessDeniedException",
    "KMS.AccessDeniedException",
}
_THROTTLE = {
    "Throttling",
    "ThrottlingException",
    "SlowDown",
    "RequestLimitExceeded",
    "TooManyRequestsException",
    "WAFLimitsExceededException",
}
_NOTFOUND = {"NoSuchKey", "NoSuchBucket", "WAFNonexistentItemException", "NotFound", "404"}


def map_aws_error(exc: BaseException) -> CloudLogPickerError:
    """Map SDK exceptions to stable codes; messages never include request details."""
    if isinstance(exc, CloudLogPickerError):
        # Already mapped (e.g. raised from the AssumeRole refresh callback inside a later API call).
        return exc
    if isinstance(exc, NoCredentialsError | TokenRetrievalError):
        return AuthError("credentials unavailable")
    if isinstance(exc, ClientError):
        code = exc.response.get("Error", {}).get("Code", "")
        status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode", 0)
        if code in ("PreconditionFailed",) or status == 412:
            return SourceChangedError("object changed (precondition failed)")
        if code in _AUTH:
            return AuthError(f"auth error {code}", code=ErrorCode.AUTH_EXPIRED)
        if code in _DENIED or status == 403:
            return AccessDeniedError(f"access denied ({code or status})")
        if code in _NOTFOUND or status == 404:
            return NotFoundError(f"not found ({code or status})")
        if code in _THROTTLE or status == 429:
            return TransientError(f"throttled ({code})", code=ErrorCode.THROTTLED)
        if status >= 500:
            return TransientError(f"server error {status}")
        return CloudLogPickerError(f"aws error {code}")
    if isinstance(exc, BotoConnectionError | ReadTimeoutError):
        return TransientError("connection error")
    if isinstance(exc, BotoCoreError):
        return TransientError(type(exc).__name__)
    return CloudLogPickerError(type(exc).__name__)
