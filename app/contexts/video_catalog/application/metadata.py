import asyncio
import json
import math
from pathlib import Path
from typing import Any, Dict, Optional

from app.contexts.video_catalog.application.tagging import build_video_tags
from app.support.media_types import (
    finite_number_or_none,
    get_compatibility_label,
    lower_or_none,
    normalize_probe_info,
    should_try_direct_playback,
)
from app.support.utils import read_json_file, run_subprocess, url_quote, write_json_file


class VideoMetadataMixin:
    # Load cached codec probe results.
    def _load_codec_cache(self) -> Dict[str, Dict[str, Any]]:
        raw = read_json_file(self.codec_cache_file, {})
        return raw if isinstance(raw, dict) else {}

    # Persist cached codec probe results.
    def _save_codec_cache(self) -> None:
        write_json_file(self.codec_cache_file, self.codec_cache)

    # Probe media metadata with ffprobe under concurrency control.
    async def probe_media_info(self, file_path: Path) -> Dict[str, Any]:
        async with self._get_probe_semaphore():
            return await asyncio.get_running_loop().run_in_executor(self.executor, self._probe_media_info_sync, file_path)

    # Run ffprobe synchronously for executor-based metadata reads.
    def _probe_media_info_sync(self, file_path: Path) -> Dict[str, Any]:
        try:
            result = run_subprocess(
                [
                    "ffprobe",
                    "-v",
                    "error",
                    "-show_entries",
                    "stream=codec_type,codec_name,width,height:format=duration",
                    "-of",
                    "json",
                    str(file_path),
                ],
                timeout=5,
            )
            if result.returncode != 0:
                raise RuntimeError(result.stderr)
            parsed = json.loads(result.stdout or "{}")
            streams = parsed.get("streams") if isinstance(parsed, dict) else []
            streams = streams if isinstance(streams, list) else []
            video_stream = next((stream for stream in streams if stream.get("codec_type") == "video"), {})
            audio_stream = next((stream for stream in streams if stream.get("codec_type") == "audio"), {})
            duration_raw = (parsed.get("format") or {}).get("duration") if isinstance(parsed, dict) else None
            duration = float(duration_raw) if duration_raw not in (None, "") else None
            return normalize_probe_info(
                {
                    "videoCodec": lower_or_none(video_stream.get("codec_name")),
                    "audioCodec": lower_or_none(audio_stream.get("codec_name")),
                    "width": finite_number_or_none(video_stream.get("width")),
                    "height": finite_number_or_none(video_stream.get("height")),
                    "duration": duration if duration and math.isfinite(duration) else None,
                    "probed": True,
                    "detailsProbed": True,
                }
            )
        except Exception:
            return normalize_probe_info({"probed": True, "detailsProbed": True})

    # Build the API representation for one indexed video.
    async def build_video_response(self, item: Dict[str, Any], absolute_path: Optional[Path] = None) -> Dict[str, Any]:
        cache_key = f"{item['relativePath']}:{item['modifiedAt']}"
        media_info = normalize_probe_info(self.codec_cache.get(cache_key))
        if not media_info["probed"] or not media_info["detailsProbed"]:
            full_path = absolute_path or (self.assets_root / item["relativePath"])
            media_info = await self.probe_media_info(full_path)
            self.codec_cache[cache_key] = media_info

        return {
            "name": item["name"],
            "relativePath": item["relativePath"],
            "size": item["size"],
            "modifiedAt": item["modifiedAt"],
            "extension": item["extension"],
            "codec": media_info["videoCodec"],
            "videoCodec": media_info["videoCodec"],
            "audioCodec": media_info["audioCodec"],
            "width": media_info["width"],
            "height": media_info["height"],
            "duration": media_info["duration"],
            "browserNative": should_try_direct_playback(item["extension"], media_info),
            "compatibility": get_compatibility_label(item["extension"], media_info),
            "tags": build_video_tags(item, media_info, self.tag_keywords),
            "thumbnailUrl": f"/api/thumbnail?file={url_quote(item['relativePath'])}",
        }
