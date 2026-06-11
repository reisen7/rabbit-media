from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict

from app.support.utils import get_nested, parse_int, read_app_config, resolve_cache_root


@dataclass(frozen=True)
class ServerConfig:
    port: int


@dataclass(frozen=True)
class CacheConfig:
    root: Path


@dataclass(frozen=True)
class AssetsConfig:
    root: Path


@dataclass(frozen=True)
class AdminConfig:
    database_path: Path
    initial_username: str
    initial_password: str
    session_hours: int


@dataclass(frozen=True)
class AppConfig:
    root_dir: Path
    values: Dict[str, Any]
    server: ServerConfig
    cache: CacheConfig
    assets: AssetsConfig
    admin: AdminConfig

    @property
    def port(self) -> int:
        return self.server.port

    @property
    def cache_root(self) -> Path:
        return self.cache.root

    @property
    def assets_root(self) -> Path:
        return self.assets.root

    @property
    def admin_database_path(self) -> Path:
        return self.admin.database_path


def resolve_assets_root(root_dir: Path, config: Dict[str, Any]) -> Path:
    raw_value = get_nested(config, ["assets", "dir"], None)
    if raw_value is None:
        raw_value = get_nested(config, ["assets", "path"], ".")
    value = str(raw_value or ".").strip() or "."
    configured_path = Path(value)
    return (configured_path if configured_path.is_absolute() else root_dir / configured_path).resolve()


def resolve_admin_database_path(root_dir: Path, cache_root: Path, config: Dict[str, Any]) -> Path:
    raw_value = get_nested(config, ["admin", "database"], None)
    if raw_value is None:
        raw_value = get_nested(config, ["admin", "db"], cache_root / "admin.sqlite3")
    configured_path = Path(str(raw_value or cache_root / "admin.sqlite3"))
    return (configured_path if configured_path.is_absolute() else root_dir / configured_path).resolve()


def load_app_config(root_dir: Path) -> AppConfig:
    values = read_app_config(root_dir)
    cache_root = resolve_cache_root(root_dir, values)
    initial_username = str(get_nested(values, ["admin", "initialUsername"], "admin") or "admin").strip() or "admin"
    initial_password = str(get_nested(values, ["admin", "initialPassword"], "admin") or "admin")
    return AppConfig(
        root_dir=root_dir,
        values=values,
        server=ServerConfig(
            port=parse_int(get_nested(values, ["server", "port"], 3000), 3000),
        ),
        cache=CacheConfig(
            root=cache_root,
        ),
        assets=AssetsConfig(
            root=resolve_assets_root(root_dir, values),
        ),
        admin=AdminConfig(
            database_path=resolve_admin_database_path(root_dir, cache_root, values),
            initial_username=initial_username,
            initial_password=initial_password,
            session_hours=max(1, parse_int(get_nested(values, ["admin", "sessionHours"], 24), 24)),
        ),
    )
