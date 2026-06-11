from dataclasses import dataclass


@dataclass(frozen=True)
class AdminPrincipal:
    username: str


@dataclass(frozen=True)
class AdminSession:
    token: str
    username: str
    expires_at: str
