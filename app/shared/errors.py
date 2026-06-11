from dataclasses import dataclass
from typing import Optional


@dataclass
class ApplicationError(Exception):
    message: str
    details: Optional[str] = None


class NotFoundError(ApplicationError):
    pass


class InvalidRangeError(ValueError):
    pass
