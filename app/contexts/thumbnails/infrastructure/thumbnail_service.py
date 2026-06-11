import asyncio
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, Optional

from app.support.media_types import finite_number_or_none
from app.support.utils import run_subprocess, sha1_text


class ThumbnailService:
    """Infrastructure adapter for cached ffmpeg thumbnail generation."""

    def __init__(self, cache_dir: Path, executor: ThreadPoolExecutor, max_concurrent: int) -> None:
        self.cache_dir = cache_dir
        self.executor = executor
        self.max_concurrent = max(1, max_concurrent)
        self.jobs: Dict[str, asyncio.Future] = {}
        self.semaphore: Optional[asyncio.Semaphore] = None
        self.semaphore_loop: Optional[asyncio.AbstractEventLoop] = None

    def _get_semaphore(self) -> asyncio.Semaphore:
        loop = asyncio.get_running_loop()
        if self.semaphore is None or self.semaphore_loop is not loop:
            self.semaphore = asyncio.Semaphore(self.max_concurrent)
            self.semaphore_loop = loop
        return self.semaphore

    async def ensure_thumbnail(self, source: Dict[str, Any], codec_cache: Dict[str, Dict[str, Any]]) -> Path:
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        item = source["indexedVideo"]
        cache_key = sha1_text(f"{item['relativePath']}|{item['modifiedAt']}|thumb-mid-v1")
        output_path = self.cache_dir / f"{cache_key}.jpg"
        if output_path.exists() and output_path.stat().st_size > 0:
            return output_path

        loop = asyncio.get_running_loop()
        existing = self.jobs.get(cache_key)
        if existing:
            if existing.get_loop() is loop:
                return Path(await existing)
            self.jobs.pop(cache_key, None)

        async with self._get_semaphore():
            if output_path.exists() and output_path.stat().st_size > 0:
                return output_path
            existing = self.jobs.get(cache_key)
            if existing:
                if existing.get_loop() is loop:
                    return Path(await existing)
                self.jobs.pop(cache_key, None)
            future = loop.create_future()
            self.jobs[cache_key] = future
            try:
                await loop.run_in_executor(
                    self.executor,
                    self._run_thumbnail,
                    source["absolutePath"],
                    output_path,
                    source["indexedVideo"],
                    codec_cache,
                )
                future.set_result(str(output_path))
                return output_path
            except Exception as error:
                future.set_exception(error)
                raise
            finally:
                self.jobs.pop(cache_key, None)

    def _run_thumbnail(
        self,
        input_path: Path,
        output_path: Path,
        item: Dict[str, Any],
        codec_cache: Dict[str, Dict[str, Any]],
    ) -> None:
        duration = finite_number_or_none(codec_cache.get(f"{item['relativePath']}:{item['modifiedAt']}", {}).get("duration"))
        seek_seconds = max(1, min(30, int((duration or 10) / 2)))
        result = run_subprocess(
            [
                "ffmpeg",
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-ss",
                str(seek_seconds),
                "-i",
                str(input_path),
                "-frames:v",
                "1",
                "-vf",
                "scale='min(480,iw)':-2",
                "-q:v",
                "4",
                str(output_path),
            ],
            timeout=15,
        )
        if result.returncode != 0:
            raise RuntimeError(result.stderr.strip() or "ffmpeg thumbnail failed")
