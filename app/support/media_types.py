import math
from typing import Any, Dict, Optional


VIDEO_EXTENSIONS = {
    ".mp4",
    ".mkv",
    ".avi",
    ".mov",
    ".wmv",
    ".flv",
    ".webm",
    ".m4v",
    ".ts",
    ".m2ts",
    ".3gp",
}
BROWSER_NATIVE_EXTENSIONS = {".mp4", ".webm", ".m4v"}
BROWSER_NATIVE_VIDEO_CODECS = {
    ".mp4": {"h264", "av1"},
    ".m4v": {"h264", "av1"},
    ".webm": {"vp8", "vp9", "av1"},
}
BROWSER_NATIVE_AUDIO_CODECS = {
    ".mp4": {"aac", "mp3"},
    ".m4v": {"aac", "mp3"},
    ".webm": {"opus", "vorbis"},
}
EXCLUDED_DIRS = {
    "node_modules",
    ".git",
    ".cache",
    ".transcode-cache",
    ".thumb-cache",
    ".subtitle-cache",
    ".ai-tag-cache",
    ".understanding-cache",
    "__pycache__",
    ".pytest_cache",
    "auto_ai_subtitle_clone_test",
}
MIME_BY_EXT = {
    ".mp4": "video/mp4",
    ".m4v": "video/mp4",
    ".webm": "video/webm",
    ".mov": "video/quicktime",
    ".wmv": "video/x-ms-wmv",
    ".avi": "video/x-msvideo",
    ".mkv": "video/x-matroska",
}


# Return the response MIME type for a media extension.
def guess_mime_by_ext(ext: str) -> str:
    return MIME_BY_EXT.get(ext.lower(), "application/octet-stream")


# Normalize a string-like codec value to lowercase.
def lower_or_none(value: Any) -> Optional[str]:
    if isinstance(value, str) and value:
        return value.lower()
    return None


# Convert numeric metadata to a finite float.
def finite_number_or_none(value: Any) -> Optional[float]:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


# Normalize ffprobe metadata into the service response shape.
def normalize_probe_info(info: Any) -> Dict[str, Any]:
    if not isinstance(info, dict):
        info = {}
    return {
        "videoCodec": lower_or_none(info.get("videoCodec")),
        "audioCodec": lower_or_none(info.get("audioCodec")),
        "width": finite_number_or_none(info.get("width")),
        "height": finite_number_or_none(info.get("height")),
        "duration": finite_number_or_none(info.get("duration")),
        "probed": bool(info.get("probed") or info.get("videoCodec") or info.get("audioCodec")),
        "detailsProbed": bool(info.get("detailsProbed")),
    }


# Check whether the browser can natively decode the media.
def is_browser_native_media(extension: str, media_info: Dict[str, Any]) -> bool:
    if extension not in BROWSER_NATIVE_EXTENSIONS:
        return False
    video_codecs = BROWSER_NATIVE_VIDEO_CODECS.get(extension, set())
    if not media_info.get("videoCodec") or media_info["videoCodec"] not in video_codecs:
        return False
    audio_codec = media_info.get("audioCodec")
    if not audio_codec:
        return True
    return audio_codec in BROWSER_NATIVE_AUDIO_CODECS.get(extension, set())


# Decide whether direct playback is worth trying before transcoding.
def should_try_direct_playback(extension: str, media_info: Dict[str, Any]) -> bool:
    return is_browser_native_media(extension, media_info) or (
        extension in BROWSER_NATIVE_EXTENSIONS and not media_info.get("videoCodec")
    )


# Return a compact compatibility label for frontend display.
def get_compatibility_label(extension: str, media_info: Dict[str, Any]) -> str:
    if extension not in BROWSER_NATIVE_EXTENSIONS:
        return "transcode-required"
    if not media_info.get("videoCodec"):
        return "unknown"
    return "native" if is_browser_native_media(extension, media_info) else "transcode-required"
