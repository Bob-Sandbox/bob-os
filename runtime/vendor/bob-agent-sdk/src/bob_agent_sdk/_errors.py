"""Exceptions raised by the SDK."""

from __future__ import annotations

from typing import Any

from acp import RequestError

_AUTH_REQUIRED = -32000


class BobSDKError(Exception):
    """Base class for all SDK errors."""


class CLINotFoundError(BobSDKError):
    """The `bob` executable could not be found."""


class CLIConnectionError(BobSDKError):
    """The SDK is not connected to a Bob process, or the connection broke."""


class ProcessError(BobSDKError):
    """The Bob process exited unexpectedly."""

    def __init__(self, exit_code: int | None, stderr: str) -> None:
        self.exit_code = exit_code
        self.stderr = stderr
        message = f"Bob exited unexpectedly (exit code {exit_code})"
        if stderr:
            message += f"\n{stderr}"
        super().__init__(message)


class ACPError(BobSDKError):
    """Bob answered a request with a JSON-RPC error.

    For an internal error (code -32603) the message is only "Internal error";
    Bob puts the cause in `data["details"]`, so the text of the error includes it.
    """

    def __init__(self, code: int, message: str, data: Any = None) -> None:
        self.code = code
        self.message = message
        self.data = data
        self.details = _details(message, data)
        text = f"{message}: {self.details}" if self.details else message
        super().__init__(f"{text} (code {code})")

    @classmethod
    def from_request_error(cls, error: RequestError) -> BobSDKError:
        if error.code == _AUTH_REQUIRED:
            return AuthenticationError(f"Bob rejected the login: {error}")
        return ACPError(error.code, str(error), error.data)


class AuthenticationError(BobSDKError):
    """There is no Bob API key, or Bob did not accept the login."""


_DETAILS_LIMIT = 2000


def _details(message: str, data: Any) -> str:
    """The cause that a JSON-RPC error carries in its data, if the message does not say it."""
    if isinstance(data, dict):
        data = data.get("details")
    if not isinstance(data, str) or not data.strip() or data in message:
        return ""
    return data.strip()[:_DETAILS_LIMIT]
