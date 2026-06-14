from dataclasses import dataclass
import socket
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Protocol
from urllib.parse import quote

from app.models.ranges import ByteRange, parse_range_header
from app.infrastructure.file_reader import iter_file as iter_playback_file
from app.support.media_types import BROWSER_NATIVE_EXTENSIONS, guess_mime_by_ext


class IndexedVideoResolver(Protocol):
    async def stat_indexed_video(self, relative_path: str) -> Optional[Dict[str, Any]]:
        ...


class CastGateway(Protocol):
    def discover(self, timeout: float = 2.0) -> List[Dict[str, str]]:
        ...

    def play(self, device_id: str, media_url: str, title: str, mime_type: str) -> Dict[str, Any]:
        ...


@dataclass(frozen=True)
class StreamableVideo:
    path: Path
    size: int
    media_type: str
    cache_control: str
    source: Dict[str, Any]


class PlaybackService:
    def __init__(self, catalog: IndexedVideoResolver, cast_gateway: Optional[CastGateway] = None) -> None:
        self.catalog = catalog
        self.cast_gateway = cast_gateway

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

    async def list_cast_devices(self, timeout: float = 2.0) -> List[Dict[str, str]]:
        if not self.cast_gateway:
            return []
        return self.cast_gateway.discover(timeout=timeout)

    async def play_on_cast_device(
        self,
        device_id: str,
        source: Dict[str, Any],
        base_url: str,
        prefer_transcode: bool = False,
    ) -> Dict[str, Any]:
        if not self.cast_gateway:
            raise ValueError("Casting is not available")
        relative_path = source["indexedVideo"]["relativePath"]
        extension = str(source["indexedVideo"].get("extension") or "").lower()
        use_transcode = prefer_transcode or extension not in BROWSER_NATIVE_EXTENSIONS
        endpoint = "/api/transcode" if use_transcode else "/api/stream"
        mime_type = "video/mp4" if use_transcode else guess_mime_by_ext(extension)
        media_url = f"{base_url.rstrip('/')}{endpoint}?file={quote(relative_path, safe='')}"
        result = self.cast_gateway.play(
            device_id,
            media_url,
            source["indexedVideo"].get("name") or relative_path,
            mime_type,
        )
        return {
            **result,
            "mode": "transcode" if use_transcode else "direct",
        }


def request_base_url_for_lan(host_header: str, scheme: str = "http") -> str:
    host = str(host_header or "").strip()
    if not host:
        host = "127.0.0.1"
    hostname, port = split_host_port(host)
    if hostname in {"localhost", "127.0.0.1", "::1", "[::1]"}:
        hostname = local_lan_ip()
    return f"{scheme}://{hostname}{(':' + port) if port else ''}"


def split_host_port(host: str) -> tuple:
    if host.startswith("["):
        end = host.find("]")
        if end >= 0:
            name = host[: end + 1]
            rest = host[end + 1 :]
            return name, rest[1:] if rest.startswith(":") else ""
    name, sep, port = host.rpartition(":")
    if sep and port.isdigit():
        return name, port
    return host, ""


def local_lan_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("8.8.8.8", 80))
            return sock.getsockname()[0]
    except OSError:
        return "127.0.0.1"
