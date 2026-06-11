import asyncio
import subprocess
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from app.contexts.transcoding.infrastructure.ffmpeg_transcode_service import (
    build_h264_hls_args,
    build_h264_pipe_args,
    normalize_live_decode_mode,
)
from app.support.utils import sha1_text


class LiveHlsNotReady(RuntimeError):
    pass


class LiveTranscodeService:
    """Infrastructure adapter for live ffmpeg transcode process management."""

    def __init__(
        self,
        cache_root: Path,
        active: Dict[str, Dict[str, Any]],
        max_active: int,
        lock_factory: Callable[[], asyncio.Lock],
    ) -> None:
        self.live_hls_root = cache_root / "live-hls"
        self.active = active
        self.max_active = max(1, max_active)
        self.lock_factory = lock_factory

    async def cleanup_live_transcodes(self) -> None:
        for live_key, item in list(self.active.items()):
            process = item.get("process")
            if not process or process.returncode is not None:
                self.active.pop(live_key, None)

    async def stop_live_process(self, process: Any) -> None:
        if not process:
            return
        if process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass
        try:
            await asyncio.wait_for(process.wait(), timeout=3)
        except asyncio.TimeoutError:
            pass

    async def stop_live_transcode(self, live_key: str) -> None:
        item = self.active.pop(live_key, None)
        if item:
            await self.stop_live_process(item.get("process"))

    async def start_live_process(
        self,
        live_key: str,
        args: List[str],
        metadata: Dict[str, Any],
        stdout_pipe: bool = True,
        reuse_existing: bool = False,
        prepare_start: Optional[Callable[[], None]] = None,
    ) -> Any:
        lock = self.lock_factory()
        async with lock:
            await self.cleanup_live_transcodes()
            if reuse_existing:
                current = self.active.get(live_key)
                process = current.get("process") if current else None
                if process and process.returncode is None:
                    current["lastAccessed"] = time.time()
                    return process
            await self.stop_live_transcode(live_key)
            await self.cleanup_live_transcodes()
            if prepare_start:
                prepare_start()
            while len(self.active) >= self.max_active:
                oldest_key = min(self.active, key=lambda key: self.active[key].get("startedAt", 0))
                await self.stop_live_transcode(oldest_key)
                await self.cleanup_live_transcodes()

            process = await asyncio.create_subprocess_exec(
                *args,
                stdout=asyncio.subprocess.PIPE if stdout_pipe else subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            self.active[live_key] = {
                **metadata,
                "process": process,
                "startedAt": time.time(),
                "lastAccessed": time.time(),
            }
            return process

    async def start_live_transcode(
        self,
        live_key: str,
        input_path: Path,
        decode_mode: str,
        start_time: float = 0,
    ) -> Any:
        return await self.start_live_process(
            live_key,
            build_h264_pipe_args(input_path, decode_mode=decode_mode, start_time=start_time),
            {"file": live_key, "decodeMode": decode_mode, "streamType": "mp4", "startTime": start_time},
        )

    async def start_live_mp4_from_source(self, source: Dict[str, Any], decode: str, start: float) -> Tuple[str, Any]:
        duration = float(source["indexedVideo"].get("duration") or 0)
        start_time = self._clamp_start_time(start, duration)
        live_key = f"{source['indexedVideo']['relativePath']}:{start_time:.3f}"
        process = await self.start_live_transcode(
            live_key,
            source["absolutePath"],
            normalize_live_decode_mode(decode),
            start_time=start_time,
        )
        return live_key, process

    def resolve_live_hls_dir(self, hls_key: str) -> Optional[Path]:
        if len(hls_key) != 40 or any(char not in "0123456789abcdef" for char in hls_key):
            return None
        root = self.live_hls_root.resolve()
        path = (root / hls_key).resolve()
        try:
            path.relative_to(root)
        except ValueError:
            return None
        return path

    def clear_live_hls_dir(self, hls_dir: Path) -> None:
        root = self.live_hls_root.resolve()
        resolved = hls_dir.resolve()
        try:
            resolved.relative_to(root)
        except ValueError:
            return
        resolved.mkdir(parents=True, exist_ok=True)
        for item in resolved.iterdir():
            if item.is_file():
                item.unlink()

    def live_hls_playlist_ready(self, playlist_path: Path) -> bool:
        try:
            content = playlist_path.read_text(encoding="utf-8")
        except OSError:
            return False
        return "#EXTINF" in content and ".ts" in content

    async def wait_for_live_hls_playlist(self, playlist_path: Path, process: Any) -> None:
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            if self.live_hls_playlist_ready(playlist_path):
                return
            if process and process.returncode is not None:
                break
            await asyncio.sleep(0.25)
        if self.live_hls_playlist_ready(playlist_path):
            return
        raise LiveHlsNotReady("Waiting for the first HLS segment timed out")

    async def hls_playlist_text_from_source(self, source: Dict[str, Any], decode: str, start: float) -> str:
        relative_path = source["indexedVideo"]["relativePath"]
        decode_mode = normalize_live_decode_mode(decode)
        duration = float(source["indexedVideo"].get("duration") or 0)
        start_time = self._clamp_start_time(start, duration)
        hls_key = sha1_text(f"{relative_path}|{source['modifiedAtIso']}|{decode_mode}|{start_time:.3f}|hls-v1")
        hls_dir = self.resolve_live_hls_dir(hls_key)
        if not hls_dir:
            raise FileNotFoundError("Live HLS path not found")
        playlist_path = hls_dir / "index.m3u8"
        segment_pattern = hls_dir / "segment-%05d.ts"
        process = await self.start_live_process(
            f"hls:{hls_key}",
            build_h264_hls_args(
                source["absolutePath"],
                playlist_path,
                segment_pattern,
                f"/api/transcode-live-hls/segment/{hls_key}/",
                decode_mode=decode_mode,
                start_time=start_time,
            ),
            {
                "file": relative_path,
                "decodeMode": decode_mode,
                "streamType": "hls",
                "hlsKey": hls_key,
                "startTime": start_time,
            },
            stdout_pipe=False,
            reuse_existing=True,
            prepare_start=lambda: self.clear_live_hls_dir(hls_dir),
        )
        await self.wait_for_live_hls_playlist(playlist_path, process)
        return playlist_path.read_text(encoding="utf-8")

    def resolve_hls_segment(self, hls_key: str, segment_name: str) -> Optional[Path]:
        hls_dir = self.resolve_live_hls_dir(hls_key)
        if not hls_dir or "/" in segment_name or "\\" in segment_name or not segment_name.endswith(".ts"):
            return None
        segment_path = (hls_dir / segment_name).resolve()
        try:
            segment_path.relative_to(hls_dir.resolve())
        except ValueError:
            return None
        if not segment_path.exists() or not segment_path.is_file():
            return None
        return segment_path

    async def release_live_transcode(self, live_key: str, process: Any) -> None:
        lock = self.lock_factory()
        async with lock:
            current = self.active.get(live_key)
            if current and current.get("process") is process:
                self.active.pop(live_key, None)
        await self.stop_live_process(process)

    def _clamp_start_time(self, start: float, duration: float) -> float:
        return max(0.0, min(float(start or 0), max(0.0, duration - 1) if duration > 1 else float(start or 0)))
