# Photo Box
# Licence: not chosen yet. See docs/DECISIONS.md.
"""Errors the Box raises. Each carries a plain message a person can act on."""


class BoxError(Exception):
    status = 400

    def __init__(self, message: str, status: int | None = None, **extra):
        super().__init__(message)
        self.message = message
        if status is not None:
            self.status = status
        self.extra = extra


class NotFound(BoxError):
    status = 404


class Forbidden(BoxError):
    status = 403


class SignInNeeded(BoxError):
    status = 401


class Conflict(BoxError):
    status = 409


class TooLarge(BoxError):
    status = 413


class Wait(BoxError):
    status = 429


class NotSetUp(Exception):
    """The folder has no Box in it yet."""
