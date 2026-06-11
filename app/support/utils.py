import hashlib
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional


# Format a filesystem timestamp as UTC ISO text.
def utc_iso_from_timestamp(value: float) -> str:
    return datetime.fromtimestamp(value, timezone.utc).isoformat().replace("+00:00", "Z")


# Return the current UTC time as ISO text.
def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


# Hash text for stable cache keys.
def sha1_text(value: str) -> str:
    return hashlib.sha1(value.encode("utf-8")).hexdigest()


# Read JSON with a fallback for missing or invalid files.
def read_json_file(path: Path, fallback: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return fallback


# Write JSON using a consistent pretty UTF-8 format.
def write_json_file(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


# Normalize client-facing relative paths to forward slashes.
def normalize_relative_path(value: str) -> str:
    return str(value or "").replace("\\", "/").lstrip("/")


# Resolve a relative path while preventing traversal outside the root.
def resolve_safe_path(root_dir: Path, relative_path: str) -> Optional[Path]:
    normalized = normalize_relative_path(relative_path)
    if not normalized or Path(normalized).is_absolute():
        return None

    root = root_dir.resolve()
    resolved = (root / normalized).resolve()
    try:
        resolved.relative_to(root)
    except ValueError:
        return None
    return resolved


# Parse an integer-like value with a fallback.
def parse_int(value: Any, fallback: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return fallback


# Read a nested config value with a fallback.
def get_nested(config: Dict[str, Any], keys: Iterable[str], fallback: Any) -> Any:
    current: Any = config
    for key in keys:
        if not isinstance(current, dict) or key not in current:
            return fallback
        current = current[key]
    return fallback if current is None else current


# Normalize strings, lists, tuples, or sets into unique string values.
def normalize_string_list(value: Any) -> List[str]:
    if isinstance(value, str):
        candidates = [value]
    elif isinstance(value, (list, tuple, set)):
        candidates = list(value)
    else:
        return []

    values = []
    seen = set()
    for item in candidates:
        text = str(item).strip()
        if text and text not in seen:
            seen.add(text)
            values.append(text)
    return values


# Resolve the configured cache root without allowing it to equal the project root.
def resolve_cache_root(root_dir: Path, config: Dict[str, Any]) -> Path:
    raw_value = get_nested(config, ["cache", "dir"], ".cache")
    value = str(raw_value or ".cache").strip() or ".cache"
    configured_path = Path(value)
    resolved = configured_path if configured_path.is_absolute() else root_dir / configured_path
    resolved = resolved.resolve()
    if resolved == root_dir.resolve():
        return (root_dir / ".cache").resolve()
    return resolved


# Load the project config file as a dictionary.
def read_app_config(root_dir: Path) -> Dict[str, Any]:
    value = read_json_file(root_dir / "config.json", {})
    return value if isinstance(value, dict) else {}


# Run an external process and capture its output.
def run_subprocess(args: List[str], timeout: Optional[int] = None, cwd: Optional[Path] = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        args,
        cwd=str(cwd) if cwd else None,
        text=True,
        capture_output=True,
        timeout=timeout,
        check=False,
    )


# Hide the local root path in user-facing error details.
def redact_local_path(message: str, root_dir: Path) -> str:
    return str(message or "").replace(str(root_dir), "<root>")


# Hide multiple local roots in user-facing error details.
def redact_local_paths(message: str, roots: Iterable[Path]) -> str:
    value = str(message or "")
    for index, root in enumerate(roots):
        replacement = "<root>" if index == 0 else f"<root:{index + 1}>"
        value = value.replace(str(root), replacement)
    return value


# URL-encode a relative path for query strings.
def url_quote(value: str) -> str:
    from urllib.parse import quote

    return quote(value)


# Create the default status payload for cache batch jobs.
def create_bulk_job_status(cache_name: str) -> Dict[str, Any]:
    return {
        "cache": cache_name,
        "status": "idle",
        "running": False,
        "total": 0,
        "queued": 0,
        "ready": 0,
        "skipped": 0,
        "failed": 0,
        "currentIndex": 0,
        "currentFile": None,
        "lastError": None,
        "logs": [],
    }
