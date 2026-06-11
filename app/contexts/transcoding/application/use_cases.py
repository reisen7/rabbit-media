from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from app.contexts.transcoding.infrastructure.ffmpeg_transcode_service import TranscodeService
from app.contexts.transcoding.infrastructure.live_transcode_service import LiveHlsNotReady, LiveTranscodeService


class TranscodingUseCases:
    def __init__(self, cached_transcodes: TranscodeService, live_transcodes: LiveTranscodeService) -> None:
        self.cached_transcodes = cached_transcodes
        self.live_transcodes = live_transcodes

    async def ensure_playable_transcode(self, source: Dict[str, Any]) -> Path:
        return await self.cached_transcodes.ensure_playable_transcode(
            source["absolutePath"],
            source["modifiedAtIso"],
        )

    async def get_cache_state(self, source: Dict[str, Any]) -> Dict[str, Any]:
        return await self.cached_transcodes.get_cache_state(source["absolutePath"], source["modifiedAtIso"])

    def start_playable_transcode(self, source: Dict[str, Any]) -> None:
        self.cached_transcodes.start_playable_transcode(source["absolutePath"], source["modifiedAtIso"])

    async def start_live_mp4(self, source: Dict[str, Any], decode: str, start: float) -> Tuple[str, Any]:
        return await self.live_transcodes.start_live_mp4_from_source(source, decode, start)

    async def release_live_transcode(self, live_key: str, process: Any) -> None:
        await self.live_transcodes.release_live_transcode(live_key, process)

    async def hls_playlist_text(self, source: Dict[str, Any], decode: str, start: float) -> str:
        return await self.live_transcodes.hls_playlist_text_from_source(source, decode, start)

    def resolve_hls_segment(self, hls_key: str, segment_name: str) -> Optional[Path]:
        return self.live_transcodes.resolve_hls_segment(hls_key, segment_name)


__all__ = ["LiveHlsNotReady", "TranscodingUseCases"]
