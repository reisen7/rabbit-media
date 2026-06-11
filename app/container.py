from pathlib import Path
from typing import Any, Dict, Optional

from app.contexts.admin.application.use_cases import AdminUseCases
from app.contexts.admin.infrastructure.sqlite_admin_repository import (
    SQLiteAdminRepository,
)
from app.contexts.admin.infrastructure.trash_service import AdminTrashService
from app.contexts.admin.infrastructure.video_import_service import (
    AdminVideoImportService,
)
from app.contexts.playback.application.use_cases import PlaybackUseCases
from app.contexts.subtitles.application.use_cases import SubtitleUseCases
from app.contexts.subtitles.infrastructure.subtitle_service import SubtitleService
from app.contexts.thumbnails.application.use_cases import ThumbnailUseCases
from app.contexts.transcoding.application.use_cases import TranscodingUseCases
from app.contexts.thumbnails.infrastructure.thumbnail_service import ThumbnailService
from app.contexts.transcoding.infrastructure.ffmpeg_transcode_service import (
    TranscodeService,
)
from app.contexts.transcoding.infrastructure.live_transcode_service import (
    LiveTranscodeService,
)
from app.contexts.video_catalog.application.media_library import MediaLibraryApplication


class ApplicationContainer(MediaLibraryApplication):
    """Application composition root for the domain-horizontal contexts."""

    def __init__(self, root_dir: Optional[Path] = None) -> None:
        super().__init__(root_dir=root_dir)
        self.thumbnail_service = ThumbnailService(
            self.thumb_cache_dir,
            self.executor,
            self.max_concurrent_thumbnails,
        )
        self.thumbnail_jobs = self.thumbnail_service.jobs
        self.transcode_service = TranscodeService(
            self.cache_root / "transcode", self.executor
        )
        self.subtitle_service = SubtitleService(
            self.root_dir,
            self.app_config,
            self.cache_root / "subtitles",
            redaction_roots=[self.root_dir, self.assets_root],
        )
        self.live_transcode_service = LiveTranscodeService(
            self.cache_root,
            self.active_live_transcodes,
            self.max_active_live_transcodes,
            self.get_live_transcode_lock,
        )
        self.transcoding = TranscodingUseCases(
            self.transcode_service, self.live_transcode_service
        )
        self.subtitles = SubtitleUseCases(self.subtitle_service)
        self.thumbnails = ThumbnailUseCases(
            self.thumbnail_service, lambda: self.codec_cache
        )
        self.playback = PlaybackUseCases(self)
        self.admin_repository = SQLiteAdminRepository(
            self.app_config.admin.database_path,
            self.app_config.admin.session_hours,
        )
        self.admin_trash = AdminTrashService(
            self.cache_root / "trash",
            self.assets_root,
        )
        self.admin_imports = AdminVideoImportService(
            self.assets_root,
            self.cache_root,
        )
        self.admin = AdminUseCases(
            self.admin_repository,
            catalog=self,
            transcoding=self.transcoding,
            subtitles=self.subtitles,
            trash=self.admin_trash,
            imports=self.admin_imports,
            initial_username=self.app_config.admin.initial_username,
            initial_password=self.app_config.admin.initial_password,
        )

    async def init(self) -> None:
        await super().init()
        await self.admin.initialize()

    async def ensure_thumbnail(self, source: Dict[str, Any]) -> Path:
        return await self.thumbnails.ensure_thumbnail(source)

    def close(self) -> None:
        self.admin_imports.close()
        super().close()
