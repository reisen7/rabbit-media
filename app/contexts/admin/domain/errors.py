class AdminAuthenticationError(Exception):
    """Raised when administrator credentials or sessions are invalid."""


class AdminValidationError(Exception):
    """Raised when an administrator command is malformed."""
