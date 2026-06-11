from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterator, Optional, Protocol

from app.contexts.playback.domain.ranges import ByteRange, parse_range_header
from app.contexts.playback.infrastructure.file_reader import iter_file as iter_playback_file
from app.support.media_types import guess_mime_by_ext


class IndexedVideoResolver(Protocol):
    async def stat_indexed_video(self, relative_path: str) -> Optional[Dict[str, Any]]:
        ...


@dataclass(frozen=True)
class StreamableVideo:
    path: Path
    size: int
    media_type: str
    cache_control: str
    source: Dict[str, Any]


class PlaybackUseCases:
    def __init__(self, catalog: IndexedVideoResolver) -> None:
        self.catalog = catalog

    async def get_streamable_video(self, relative_path: str) -> Optional[StreamableVideo]:
        source = await self.catalog.stat_indexed_video(relative_path)
        if not source:
            return None
        path = source["absolutePath"]
        return StreamableVideo(
            path=path,
            size=source["stat"].st_size,
            media_type=guess_mime_by_ext(path.suffix.lower()),
            cache_control="public, max-age=3600",
            source=source,
        )

    def parse_range_header(self, range_header: Optional[str], size: int) -> Optional[ByteRange]:
        return parse_range_header(range_header, size)

    def iter_file(self, path: Path, start: int, end: int, chunk_size: int) -> Iterator[bytes]:
        return iter_playback_file(path, start, end, chunk_size)
