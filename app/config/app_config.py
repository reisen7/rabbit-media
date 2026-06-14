import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Set


# ============================================================================
# Configuration Parsing Helpers
# ============================================================================


def _parse_int(value: Any, fallback: int) -> int:
    """Parse an integer-like value with a fallback."""
    try:
        return int(value)
    except (TypeError, ValueError):
        return fallback


def _get_nested(config: Dict[str, Any], keys: List[str], fallback: Any) -> Any:
    """Read a nested config value with a fallback."""
    current: Any = config
    for key in keys:
        if not isinstance(current, dict) or key not in current:
            return fallback
        current = current[key]
    return fallback if current is None else current


def _normalize_string_list(value: Any) -> List[str]:
    """Normalize strings, lists, tuples, or sets into unique string values."""
    if isinstance(value, str):
        candidates = [value]
    elif isinstance(value, (list, tuple, set)):
        candidates = list(value)
    else:
        candidates = []
    return [str(item).strip() for item in candidates if str(item).strip()]


def _read_json_file(path: Path, fallback: Any) -> Any:
    """Read JSON with a fallback for missing or invalid files."""
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return fallback


# ============================================================================
# Configuration Data Classes
# ============================================================================


@dataclass(frozen=True)
class ServerConfig:
    """Server configuration."""

    port: int
    max_active_live_transcodes: int
    max_concurrent_probes: int
    max_concurrent_thumbnails: int


@dataclass(frozen=True)
class CacheConfig:
    """Cache configuration."""

    root: Path


@dataclass(frozen=True)
class AssetsConfig:
    """Assets configuration."""

    root: Path


@dataclass(frozen=True)
class AdminConfig:
    """Admin configuration."""

    database_path: Path
    initial_username: str
    initial_password: str
    session_hours: int


@dataclass(frozen=True)
class TagKeyword:
    """Single tag keyword rule."""

    tag: str
    keywords: List[str]


@dataclass(frozen=True)
class TagsConfig:
    """Tags configuration."""

    keywords: List[TagKeyword]


@dataclass(frozen=True)
class OllamaConfig:
    """Ollama configuration."""

    url: str


@dataclass(frozen=True)
class AiTagsConfig:
    """AI tagging configuration."""

    model: str
    tag_profile: str
    frame_interval_seconds: int
    max_frames: int
    batch_size: int
    image_max_width: int
    request_timeout_ms: int
    sample_start_ratio: float
    sample_end_ratio: float


@dataclass(frozen=True)
class SubtitleLanguageHints:
    """Language hints for subtitle detection."""

    ko: List[str]
    ja: List[str]
    zh: List[str]
    en: List[str]


@dataclass(frozen=True)
class SubtitleBackground:
    """Background subtitle configuration."""

    enabled: bool
    interval_ms: int
    batch_size: int
    scan_limit: int


@dataclass(frozen=True)
class SubtitleOllamaConfig:
    """Ollama configuration for subtitles."""

    model: str
    frame_interval_seconds: int
    max_frames: int
    batch_size: int


@dataclass(frozen=True)
class SubtitlesConfig:
    """Subtitles configuration."""

    generator: str
    language: str
    target_language: str
    languages: Set[str]
    language_hints: SubtitleLanguageHints
    background: SubtitleBackground
    ollama: SubtitleOllamaConfig
    device: str
    translate_threads: int


@dataclass(frozen=True)
class WhisperConfig:
    """Whisper configuration."""

    bin: str
    model: str
    threads: int
    gpu: bool
    device: int
    flash_attention: bool


@dataclass(frozen=True)
class AppConfig:
    """Application configuration."""

    root_dir: Path
    server: ServerConfig
    cache: CacheConfig
    assets: AssetsConfig
    admin: AdminConfig
    tags: TagsConfig
    ollama: OllamaConfig
    ai_tags: AiTagsConfig
    subtitles: SubtitlesConfig
    whisper: WhisperConfig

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


# ============================================================================
# Configuration Loading and Resolution
# ============================================================================


def _resolve_cache_root(root_dir: Path, config: Dict[str, Any]) -> Path:
    """Resolve the cache root directory."""
    raw_value = _get_nested(config, ["cache", "dir"], ".cache")
    value = str(raw_value or ".cache").strip() or ".cache"
    configured_path = Path(value)
    resolved = (
        configured_path if configured_path.is_absolute() else root_dir / configured_path
    ).resolve()
    if resolved == root_dir.resolve():
        return (root_dir / ".cache").resolve()
    return resolved


def _resolve_assets_root(root_dir: Path, config: Dict[str, Any]) -> Path:
    """Resolve the assets root directory."""
    raw_value = _get_nested(config, ["assets", "dir"], None)
    if raw_value is None:
        raw_value = _get_nested(config, ["assets", "path"], ".")
    value = str(raw_value or ".").strip() or "."
    configured_path = Path(value)
    return (
        configured_path if configured_path.is_absolute() else root_dir / configured_path
    ).resolve()


def _resolve_admin_database_path(
    root_dir: Path, cache_root: Path, config: Dict[str, Any]
) -> Path:
    """Resolve the admin database path."""
    raw_value = _get_nested(config, ["admin", "database"], None)
    if raw_value is None:
        raw_value = _get_nested(config, ["admin", "db"], cache_root / "admin.sqlite3")
    configured_path = Path(str(raw_value or cache_root / "admin.sqlite3"))
    return (
        configured_path if configured_path.is_absolute() else root_dir / configured_path
    ).resolve()


def _resolve_subtitle_languages(config: Dict[str, Any]) -> Set[str]:
    """Resolve allowed subtitle languages."""
    raw = _get_nested(config, ["subtitles", "languages"], None)
    if raw is None:
        return {"auto"}
    languages = set(_normalize_string_list(raw))
    if not languages:
        return {"auto"}
    languages.add("auto")
    return languages


def _resolve_subtitle_device(config: Dict[str, Any]) -> str:
    """Resolve the device used by Whisper."""
    explicit_device = _get_nested(config, ["subtitles", "device"], None)
    if explicit_device not in (None, ""):
        return str(explicit_device)

    whisper_gpu = _get_nested(config, ["whisper", "gpu"], False)
    if not bool(whisper_gpu):
        return "cpu"

    whisper_device = _get_nested(config, ["whisper", "device"], 0)
    if isinstance(whisper_device, int):
        return f"cuda:{whisper_device}"

    device_text = str(whisper_device or "0").strip()
    if device_text.isdigit():
        return f"cuda:{device_text}"
    if device_text.lower().startswith("cuda"):
        return device_text
    return "cuda:0"


def _resolve_tag_keywords(config: Dict[str, Any]) -> List[TagKeyword]:
    """Resolve tag keyword rules."""
    raw_keywords = _get_nested(config, ["tags", "keywords"], None)
    if not isinstance(raw_keywords, list):
        return []

    keywords: List[TagKeyword] = []
    for item in raw_keywords:
        if not isinstance(item, dict):
            continue
        tag = str(item.get("tag", "")).strip()
        keyword_list = _normalize_string_list(item.get("keywords", []))
        if tag and keyword_list:
            keywords.append(TagKeyword(tag=tag, keywords=keyword_list))
    return keywords


def _clamp_float(value: Any, min_val: float, max_val: float, fallback: float) -> float:
    """Clamp a float value between min and max."""
    try:
        val = float(value)
        return max(min_val, min(max_val, val))
    except (TypeError, ValueError):
        return fallback


def _resolve_subtitle_language_hints(config: Dict[str, Any]) -> SubtitleLanguageHints:
    """Resolve subtitle language hints."""
    hints_raw = _get_nested(config, ["subtitles", "languageHints"], {})
    if not isinstance(hints_raw, dict):
        hints_raw = {}

    return SubtitleLanguageHints(
        ko=_normalize_string_list(hints_raw.get("ko", [])),
        ja=_normalize_string_list(hints_raw.get("ja", [])),
        zh=_normalize_string_list(hints_raw.get("zh", [])),
        en=_normalize_string_list(hints_raw.get("en", [])),
    )


def read_app_config_file(root_dir: Path) -> Dict[str, Any]:
    """Read the application config file."""
    value = _read_json_file(root_dir / "config.json", {})
    return value if isinstance(value, dict) else {}


def load_app_config(root_dir: Path) -> AppConfig:
    """Load and parse the complete application configuration."""
    root_dir = root_dir.resolve()
    config_values = read_app_config_file(root_dir)
    cache_root = _resolve_cache_root(root_dir, config_values)
    assets_root = _resolve_assets_root(root_dir, config_values)

    # Server config
    server_config = ServerConfig(
        port=_parse_int(_get_nested(config_values, ["server", "port"], 3000), 3000),
        max_active_live_transcodes=max(
            1,
            _parse_int(
                _get_nested(config_values, ["server", "maxActiveLiveTranscodes"], 2), 2
            ),
        ),
        max_concurrent_probes=max(
            1,
            _parse_int(
                _get_nested(config_values, ["server", "maxConcurrentProbes"], 2), 2
            ),
        ),
        max_concurrent_thumbnails=max(
            1,
            _parse_int(
                _get_nested(config_values, ["server", "maxConcurrentThumbnails"], 2), 2
            ),
        ),
    )

    # Admin config
    admin_config = AdminConfig(
        database_path=_resolve_admin_database_path(root_dir, cache_root, config_values),
        initial_username=str(
            _get_nested(config_values, ["admin", "initialUsername"], "admin") or "admin"
        ).strip()
        or "admin",
        initial_password=str(
            _get_nested(config_values, ["admin", "initialPassword"], "admin") or "admin"
        ),
        session_hours=max(
            1, _parse_int(_get_nested(config_values, ["admin", "sessionHours"], 24), 24)
        ),
    )

    # Subtitles background config
    background_raw = _get_nested(config_values, ["subtitles", "background"], {})
    subtitles_background = SubtitleBackground(
        enabled=(
            bool(background_raw.get("enabled", False))
            if isinstance(background_raw, dict)
            else False
        ),
        interval_ms=max(
            1000,
            _parse_int(
                (
                    background_raw.get("intervalMs", 300000)
                    if isinstance(background_raw, dict)
                    else 300000
                ),
                300000,
            ),
        ),
        batch_size=max(
            1,
            _parse_int(
                (
                    background_raw.get("batchSize", 1)
                    if isinstance(background_raw, dict)
                    else 1
                ),
                1,
            ),
        ),
        scan_limit=max(
            1,
            _parse_int(
                (
                    background_raw.get("scanLimit", 80)
                    if isinstance(background_raw, dict)
                    else 80
                ),
                80,
            ),
        ),
    )

    # Subtitles Ollama config
    ollama_raw = _get_nested(config_values, ["subtitles", "ollama"], {})
    subtitles_ollama = SubtitleOllamaConfig(
        model=str(
            ollama_raw.get("model", "openbmb/minicpm-v4.5")
            if isinstance(ollama_raw, dict)
            else ""
        ).strip(),
        frame_interval_seconds=max(
            1,
            _parse_int(
                (
                    ollama_raw.get("frameIntervalSeconds", 30)
                    if isinstance(ollama_raw, dict)
                    else 30
                ),
                30,
            ),
        ),
        max_frames=max(
            1,
            _parse_int(
                ollama_raw.get("maxFrames", 60) if isinstance(ollama_raw, dict) else 60,
                60,
            ),
        ),
        batch_size=max(
            1,
            _parse_int(
                ollama_raw.get("batchSize", 4) if isinstance(ollama_raw, dict) else 4, 4
            ),
        ),
    )

    # Subtitles config
    subtitles_config = SubtitlesConfig(
        generator=str(
            _get_nested(config_values, ["subtitles", "generator"], "whisper")
            or "whisper"
        ).strip(),
        language=str(
            _get_nested(config_values, ["subtitles", "language"], "auto") or "auto"
        ).strip(),
        target_language=str(
            _get_nested(config_values, ["subtitles", "targetLanguage"], "zh") or "zh"
        ).strip(),
        languages=_resolve_subtitle_languages(config_values),
        language_hints=_resolve_subtitle_language_hints(config_values),
        background=subtitles_background,
        ollama=subtitles_ollama,
        device=_resolve_subtitle_device(config_values),
        translate_threads=max(
            1,
            _parse_int(
                _get_nested(config_values, ["subtitles", "translateThreads"], 6), 6
            ),
        ),
    )

    # Whisper config
    whisper_config = WhisperConfig(
        bin=str(_get_nested(config_values, ["whisper", "bin"], "") or "").strip(),
        model=str(_get_nested(config_values, ["whisper", "model"], "") or "").strip(),
        threads=max(
            1, _parse_int(_get_nested(config_values, ["whisper", "threads"], 4), 4)
        ),
        gpu=bool(_get_nested(config_values, ["whisper", "gpu"], False)),
        device=_parse_int(_get_nested(config_values, ["whisper", "device"], 0), 0),
        flash_attention=bool(
            _get_nested(config_values, ["whisper", "flashAttention"], False)
        ),
    )

    # AI Tags config
    start_ratio_raw = _get_nested(config_values, ["aiTags", "sampleStartRatio"], 0.03)
    start_ratio = _clamp_float(start_ratio_raw, 0.0, 0.9, 0.03)
    end_ratio_raw = _get_nested(config_values, ["aiTags", "sampleEndRatio"], 0.97)
    end_ratio = _clamp_float(end_ratio_raw, start_ratio, 1.0, 0.97)

    ai_tags_config = AiTagsConfig(
        model=str(_get_nested(config_values, ["aiTags", "model"], "") or "").strip(),
        tag_profile=str(
            _get_nested(config_values, ["aiTags", "tagProfile"], "adult") or "adult"
        ).strip(),
        frame_interval_seconds=max(
            1,
            _parse_int(
                _get_nested(config_values, ["aiTags", "frameIntervalSeconds"], 45), 45
            ),
        ),
        max_frames=max(
            1, _parse_int(_get_nested(config_values, ["aiTags", "maxFrames"], 60), 60)
        ),
        batch_size=max(
            1, _parse_int(_get_nested(config_values, ["aiTags", "batchSize"], 2), 2)
        ),
        image_max_width=max(
            64,
            _parse_int(
                _get_nested(config_values, ["aiTags", "imageMaxWidth"], 384), 384
            ),
        ),
        request_timeout_ms=max(
            1000,
            _parse_int(
                _get_nested(config_values, ["aiTags", "requestTimeoutMs"], 120000),
                120000,
            ),
        ),
        sample_start_ratio=start_ratio,
        sample_end_ratio=end_ratio,
    )

    return AppConfig(
        root_dir=root_dir,
        server=server_config,
        cache=CacheConfig(root=cache_root),
        assets=AssetsConfig(root=assets_root),
        admin=admin_config,
        tags=TagsConfig(keywords=_resolve_tag_keywords(config_values)),
        ollama=OllamaConfig(
            url=str(_get_nested(config_values, ["ollama", "url"], "") or "").strip()
        ),
        ai_tags=ai_tags_config,
        subtitles=subtitles_config,
        whisper=whisper_config,
    )
