import asyncio
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.support.utils import run_subprocess, sha1_text

LIVE_DECODE_MODES = {"hardware", "software"}


# Normalize a requested live decode mode.
def normalize_live_decode_mode(value: str) -> str:
    return value if value in LIVE_DECODE_MODES else "software"


# Build ffmpeg arguments for producing browser-playable H.264 MP4 files.
def build_h264_args(
    input_path: Path,
    output_path: Path,
    include_audio: bool = True,
    decode_mode: str = "software",
    start_time: float = 0,
) -> List[str]:
    args = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-fflags",
        "+genpts",
        "-err_detect",
        "ignore_err",
    ]

    if normalize_live_decode_mode(decode_mode) == "hardware":
        args.extend(["-hwaccel", "auto"])

    if start_time > 0:
        args.extend(["-ss", f"{start_time:.3f}"])

    args.extend(
        [
            "-i",
            str(input_path),
            "-map",
            "0:v:0",
            "-sn",
            "-dn",
            "-vf",
            "scale=trunc(iw/2)*2:trunc(ih/2)*2",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-preset",
            "veryfast",
            "-b:v",
            "2M",
            "-maxrate",
            "2.5M",
            "-bufsize",
            "5M",
            "-g",
            "60",
        ]
    )

    if include_audio:
        args.extend(
            [
                "-map",
                "0:a:0?",
                "-af",
                "aresample=async=1:first_pts=0",
                "-c:a",
                "aac",
                "-ac",
                "2",
                "-ar",
                "44100",
                "-b:a",
                "128k",
            ]
        )
    else:
        args.append("-an")

    args.extend(
        [
            "-avoid_negative_ts",
            "make_zero",
            "-max_muxing_queue_size",
            "1024",
            "-movflags",
            "+faststart",
            "-f",
            "mp4",
            str(output_path),
        ]
    )
    return args


# Build ffmpeg arguments for live fragmented MP4 output through stdout.
def build_h264_pipe_args(
    input_path: Path,
    include_audio: bool = True,
    decode_mode: str = "software",
    start_time: float = 0,
) -> List[str]:
    args = build_h264_args(
        input_path,
        Path("pipe:1"),
        include_audio=include_audio,
        decode_mode=decode_mode,
        start_time=start_time,
    )
    args[0] = "ffmpeg"
    movflags_index = args.index("+faststart")
    args[movflags_index] = "frag_keyframe+empty_moov+default_base_moof"
    args[-1] = "pipe:1"
    return args


# Build ffmpeg arguments for Safari/iOS-friendly live HLS output.
def build_h264_hls_args(
    input_path: Path,
    playlist_path: Path,
    segment_pattern: Path,
    segment_base_url: str,
    include_audio: bool = True,
    decode_mode: str = "software",
    start_time: float = 0,
) -> List[str]:
    args = build_h264_args(
        input_path,
        playlist_path,
        include_audio=include_audio,
        decode_mode=decode_mode,
        start_time=start_time,
    )
    movflags_index = args.index("-movflags")
    del args[movflags_index : movflags_index + 2]
    format_index = args.index("-f")
    del args[format_index : format_index + 2]
    args.pop()
    args.extend(
        [
            "-f",
            "hls",
            "-hls_time",
            "4",
            "-hls_playlist_type",
            "event",
            "-hls_flags",
            "independent_segments+temp_file",
            "-hls_segment_type",
            "mpegts",
            "-hls_segment_filename",
            str(segment_pattern),
            "-hls_base_url",
            segment_base_url,
            str(playlist_path),
        ]
    )
    return args


# Manages cached playable transcodes and active background jobs.
class TranscodeService:
    # Store cache location and shared worker pool for transcode tasks.
    def __init__(self, cache_dir: Path, executor: ThreadPoolExecutor) -> None:
        self.cache_dir = cache_dir
        self.executor = executor
        self.active: Dict[str, asyncio.Future] = {}
        self.lock: Optional[asyncio.Lock] = None
        self.lock_loop: Optional[asyncio.AbstractEventLoop] = None

    # Ensure the transcode cache directory exists.
    async def ensure_cache_dir(self) -> None:
        self.cache_dir.mkdir(parents=True, exist_ok=True)

    # Return the event-loop-local lock for active transcode tracking.
    def _get_lock(self) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        if self.lock is None or self.lock_loop is not loop:
            self.lock = asyncio.Lock()
            self.lock_loop = loop
        return self.lock

    # Build a stable cache key for one source file version.
    def build_cache_key(self, source_path: Path, modified_at_iso: str) -> str:
        return sha1_text(f"{source_path}|{modified_at_iso}|mp4-h264-v2")

    # Return the cached transcode state for one source file version.
    async def get_cache_state(self, source_path: Path, modified_at_iso: str) -> Dict[str, Any]:
        await self.ensure_cache_dir()
        cache_key = self.build_cache_key(source_path, modified_at_iso)
        output_path = self.cache_dir / f"{cache_key}.mp4"
        active = cache_key in self.active

        if output_path.exists() and output_path.stat().st_size > 0:
            return {
                "cacheKey": cache_key,
                "outputPath": str(output_path),
                "status": "ready",
                "size": output_path.stat().st_size,
                "active": active,
            }

        return {
            "cacheKey": cache_key,
            "outputPath": str(output_path),
            "status": "processing" if active else "missing",
            "size": 0,
            "active": active,
        }

    # Ensure a playable transcode exists, sharing active work for the same source.
    async def ensure_playable_transcode(self, source_path: Path, modified_at_iso: str) -> Path:
        state = await self.get_cache_state(source_path, modified_at_iso)
        cache_key = state["cacheKey"]
        output_path = Path(state["outputPath"])
        if state["status"] == "ready":
            return output_path

        loop = asyncio.get_running_loop()
        existing: Optional[asyncio.Future] = None
        future: Optional[asyncio.Future] = None
        async with self._get_lock():
            candidate = self.active.get(cache_key)
            if candidate:
                if candidate.get_loop() is loop:
                    existing = candidate
                else:
                    self.active.pop(cache_key, None)

            if existing is None:
                future = loop.create_future()
                self.active[cache_key] = future

        if existing:
            return Path(await existing)

        if future is None:
            future = loop.create_future()

        try:
            temp_path = output_path.with_suffix(f".{os.getpid()}.{int(time.time() * 1000)}.tmp")
            await loop.run_in_executor(
                self.executor,
                self._run_transcode,
                source_path,
                temp_path,
                output_path,
            )
            future.set_result(str(output_path))
            return output_path
        except Exception as error:
            future.set_exception(error)
            raise
        finally:
            async with self._get_lock():
                self.active.pop(cache_key, None)

    # Run ffmpeg and atomically publish the completed transcode.
    def _run_transcode(self, source_path: Path, temp_path: Path, output_path: Path) -> None:
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        try:
            result = run_subprocess(build_h264_args(source_path, temp_path), timeout=None)
            if result.returncode != 0:
                result = run_subprocess(build_h264_args(source_path, temp_path, include_audio=False), timeout=None)
            if result.returncode != 0:
                raise RuntimeError(result.stderr.strip() or "ffmpeg transcode failed")
            temp_path.replace(output_path)
        finally:
            try:
                temp_path.unlink()
            except FileNotFoundError:
                pass

    # Start a background transcode without blocking the current request.
    def start_playable_transcode(self, source_path: Path, modified_at_iso: str) -> None:
        async def runner() -> None:
            try:
                await self.ensure_playable_transcode(source_path, modified_at_iso)
            except Exception as error:
                print(f"Background transcode failed: {error}", file=sys.stderr)

        asyncio.create_task(runner())
