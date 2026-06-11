import base64
import hashlib
import hmac
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from app.contexts.admin.domain.models import AdminSession


PASSWORD_ITERATIONS = 260000


class SQLiteAdminRepository:
    """SQLite-backed administrator user and session repository."""

    def __init__(self, database_path: Path, session_hours: int) -> None:
        self.database_path = database_path
        self.session_hours = session_hours

    def initialize(self, initial_username: str, initial_password: str) -> None:
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS admin_users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    username TEXT NOT NULL UNIQUE,
                    password_hash TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS admin_sessions (
                    token_hash TEXT PRIMARY KEY,
                    username TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )
            connection.execute("CREATE INDEX IF NOT EXISTS idx_admin_sessions_username ON admin_sessions(username)")
            count = connection.execute("SELECT COUNT(*) FROM admin_users").fetchone()[0]
            if count == 0:
                now = _now_iso()
                connection.execute(
                    """
                    INSERT INTO admin_users (username, password_hash, created_at, updated_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (initial_username, hash_password(initial_password), now, now),
                )
            connection.commit()

    def verify_password(self, username: str, password: str) -> bool:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT password_hash FROM admin_users WHERE username = ?",
                (username,),
            ).fetchone()
        if not row:
            return False
        return verify_password(password, row["password_hash"])

    def create_session(self, username: str) -> AdminSession:
        token = secrets.token_urlsafe(32)
        expires_at = datetime.now(timezone.utc) + timedelta(hours=self.session_hours)
        session = AdminSession(token=token, username=username, expires_at=_iso(expires_at))
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO admin_sessions (token_hash, username, expires_at, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (hash_token(token), username, session.expires_at, _now_iso()),
            )
            connection.commit()
        return session

    def get_session(self, token: str) -> Optional[AdminSession]:
        token_hash = hash_token(token)
        with self._connect() as connection:
            row = connection.execute(
                "SELECT token_hash, username, expires_at FROM admin_sessions WHERE token_hash = ?",
                (token_hash,),
            ).fetchone()
        if not row or not hmac.compare_digest(row["token_hash"], token_hash):
            return None
        if _parse_iso(row["expires_at"]) <= datetime.now(timezone.utc):
            self.delete_session(token)
            return None
        return AdminSession(token=token, username=row["username"], expires_at=row["expires_at"])

    def delete_session(self, token: str) -> None:
        with self._connect() as connection:
            connection.execute("DELETE FROM admin_sessions WHERE token_hash = ?", (hash_token(token),))
            connection.commit()

    def purge_expired_sessions(self) -> None:
        with self._connect() as connection:
            connection.execute(
                "DELETE FROM admin_sessions WHERE expires_at <= ?",
                (_now_iso(),),
            )
            connection.commit()

    def update_password(self, username: str, new_password: str) -> None:
        now = _now_iso()
        with self._connect() as connection:
            connection.execute(
                "UPDATE admin_users SET password_hash = ?, updated_at = ? WHERE username = ?",
                (hash_password(new_password), now, username),
            )
            connection.commit()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path)
        connection.row_factory = sqlite3.Row
        return connection


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PASSWORD_ITERATIONS)
    return "$".join(
        [
            "pbkdf2_sha256",
            str(PASSWORD_ITERATIONS),
            _b64(salt),
            _b64(digest),
        ]
    )


def verify_password(password: str, password_hash: str) -> bool:
    try:
        algorithm, iterations_text, salt_text, digest_text = password_hash.split("$", 3)
        if algorithm != "pbkdf2_sha256":
            return False
        salt = _b64decode(salt_text)
        expected = _b64decode(digest_text)
        digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, int(iterations_text))
        return hmac.compare_digest(digest, expected)
    except Exception:
        return False


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _b64(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


def _b64decode(value: str) -> bytes:
    padding = "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode(f"{value}{padding}".encode("ascii"))


def _now_iso() -> str:
    return _iso(datetime.now(timezone.utc))


def _iso(value: datetime) -> str:
    return value.isoformat().replace("+00:00", "Z")


def _parse_iso(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))
