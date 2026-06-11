import asyncio
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, Optional

from app.config import load_app_config
from app.contexts.video_catalog.application.ai_tags import AiTaggingMixin
from app.contexts.video_catalog.application.cache_batches import CacheBatchMixin
from app.contexts.video_catalog.application.indexing import VideoIndexingMixin
from app.contexts.video_catalog.application.metadata import VideoMetadataMixin
from app.contexts.video_catalog.application.queries import VideoQueryMixin
from app.contexts.video_catalog.application.tagging import resolve_tag_keywords
from app.support.utils import create_bulk_job_status, get_nested, parse_int, redact_local_paths


class MediaLibraryApplication(
    VideoQueryMixin,
    CacheBatchMixin,
    AiTaggingMixin,
    VideoMetadataMixin,
    VideoIndexingMixin,
):
    """Video catalog application facade composed from focused business slices."""

    # Build service state from config and prepare cache-backed helpers.
    def __init__(self, root_dir: Optional[Path] = None) -> None:
        self.root_dir = (root_dir or Path.cwd()).resolve()
        app_config = load_app_config(self.root_dir)
        self.app_config = app_config
        self.config = app_config.values
        self.port = app_config.port
        self.cache_root = app_config.cache_root
        self.assets_root = app_config.assets_root
        self.tag_keywords = resolve_tag_keywords(self.config)
        self.index_file = self.cache_root / "video-index.json"
        self.codec_cache_file = self.cache_root / "video-codec-cache.json"
        self.thumb_cache_dir = self.cache_root / "thumb"
        self.executor = ThreadPoolExecutor(max_workers=max(8, (os.cpu_count() or 4) * 2))
        self.max_concurrent_probes = max(
            1,
            parse_int(get_nested(self.config, ["server", "maxConcurrentProbes"], 2), 2),
        )
        self.max_concurrent_thumbnails = max(
            1,
            parse_int(get_nested(self.config, ["server", "maxConcurrentThumbnails"], 2), 2),
        )
        self.probe_semaphore: Optional[asyncio.Semaphore] = None
        self.probe_semaphore_loop: Optional[asyncio.AbstractEventLoop] = None
        self.thumbnail_semaphore: Optional[asyncio.Semaphore] = None
        self.thumbnail_semaphore_loop: Optional[asyncio.AbstractEventLoop] = None
        self.live_transcode_lock: Optional[asyncio.Lock] = None
        self.live_transcode_lock_loop: Optional[asyncio.AbstractEventLoop] = None
        self.max_active_live_transcodes = max(
            1,
            parse_int(get_nested(self.config, ["server", "maxActiveLiveTranscodes"], 2), 2),
        )
        self.video_index = []
        self.video_index_by_path: Dict[str, Dict[str, Any]] = {}
        self.codec_cache: Dict[str, Dict[str, Any]] = {}
        self.thumbnail_jobs: Dict[str, asyncio.Future] = {}
        self.ai_tag_cache_dir = self.cache_root / "ai-tags"
        self.ai_tag_jobs: Dict[str, Dict[str, Any]] = {}
        self.ai_tag_errors: Dict[str, str] = {}
        self.ai_tag_lock: Optional[asyncio.Lock] = None
        self.ai_tag_lock_loop: Optional[asyncio.AbstractEventLoop] = None
        self.active_live_transcodes: Dict[str, Dict[str, Any]] = {}
        self.index_status: Dict[str, Any] = {
            "building": False,
            "lastBuiltAt": None,
            "lastReason": None,
            "lastError": None,
        }
        self.cache_jobs = {
            "aiTags": create_bulk_job_status("ai-tags"),
            "subtitles": create_bulk_job_status("subtitles"),
        }
        self.cache_job_tasks: Dict[str, asyncio.Task] = {}
        self.cache_job_stop_requests: Dict[str, bool] = {}

    def redact_local_path(self, message: str) -> str:
        return redact_local_paths(message, [self.root_dir, self.assets_root])

    # Load persisted indexes and create runtime cache directories.
    async def init(self) -> None:
        self.video_index = self._load_index()
        self._refresh_lookup()
        self.codec_cache = self._load_codec_cache()
        await self.transcode_service.ensure_cache_dir()
        self.thumb_cache_dir.mkdir(parents=True, exist_ok=True)
        self.ai_tag_cache_dir.mkdir(parents=True, exist_ok=True)
        await self.subtitle_service.ensure_cache_dir()
        if not self.video_index:
            await self.rebuild_video_index("startup")

    # Return the event-loop-local lock used by live transcode requests.
    def get_live_transcode_lock(self) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        if self.live_transcode_lock is None or self.live_transcode_lock_loop is not loop:
            self.live_transcode_lock = asyncio.Lock()
            self.live_transcode_lock_loop = loop
        return self.live_transcode_lock

    # Stop live transcodes and release worker threads.
    def close(self) -> None:
        for item in list(self.active_live_transcodes.values()):
            process = item.get("process")
            if process and process.returncode is None:
                try:
                    process.kill()
                except ProcessLookupError:
                    pass
        self.active_live_transcodes.clear()
        for job in list(self.ai_tag_jobs.values()):
            task = job.get("task")
            if task:
                task.cancel()
        self.ai_tag_jobs.clear()
        for task in list(self.cache_job_tasks.values()):
            task.cancel()
        self.cache_job_tasks.clear()
        self.executor.shutdown(wait=False, cancel_futures=True)

    # Return the event-loop-local semaphore used to limit ffprobe calls.
    def _get_probe_semaphore(self) -> asyncio.Semaphore:
        loop = asyncio.get_running_loop()
        if self.probe_semaphore is None or self.probe_semaphore_loop is not loop:
            self.probe_semaphore = asyncio.Semaphore(self.max_concurrent_probes)
            self.probe_semaphore_loop = loop
        return self.probe_semaphore

    # Return the event-loop-local semaphore used to limit thumbnail jobs.
    def _get_thumbnail_semaphore(self) -> asyncio.Semaphore:
        loop = asyncio.get_running_loop()
        if self.thumbnail_semaphore is None or self.thumbnail_semaphore_loop is not loop:
            self.thumbnail_semaphore = asyncio.Semaphore(self.max_concurrent_thumbnails)
            self.thumbnail_semaphore_loop = loop
        return self.thumbnail_semaphore

    # Return the event-loop-local lock used by AI tag job tracking.
    def _get_ai_tag_lock(self) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        if self.ai_tag_lock is None or self.ai_tag_lock_loop is not loop:
            self.ai_tag_lock = asyncio.Lock()
            self.ai_tag_lock_loop = loop
        return self.ai_tag_lock
