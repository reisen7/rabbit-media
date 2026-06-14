from pathlib import Path
from typing import Any, Dict, Optional

from app.services.admin_service import AdminService
from app.repositories.admin_repository import (
    SQLiteAdminRepository,
)
from app.repositories.trash_repository import TrashRepository
from app.infrastructure.video_import_service import (
    AdminVideoImportService,
)
from app.services.playback_service import PlaybackService
from app.infrastructure.dlna_casting import DlnaCastService
from app.services.subtitles_service import SubtitleServiceFacade
from app.infrastructure.subtitle_service import SubtitleService
from app.services.thumbnail_service import ThumbnailServiceFacade
from app.services.transcode_service import TranscodeServiceFacade
from app.infrastructure.thumbnail_service import ThumbnailService
from app.infrastructure.ffmpeg_transcode_service import (
    TranscodeService,
)
from app.infrastructure.live_transcode_service import (
    LiveTranscodeService,
)
from app.services.media_library_service import MediaLibraryService


class ApplicationContainer(MediaLibraryService):
    """Application composition root for the three-layer architecture."""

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
        self.transcoding = TranscodeServiceFacade(
            self.transcode_service, self.live_transcode_service
        )
        self.subtitles = SubtitleServiceFacade(self.subtitle_service)
        self.thumbnails = ThumbnailServiceFacade(
            self.thumbnail_service, lambda: self.codec_cache
        )
        self.dlna_casting = DlnaCastService()
        self.playback = PlaybackService(self, self.dlna_casting)
        self.admin_repository = SQLiteAdminRepository(
            self.app_config.admin.database_path,
            self.app_config.admin.session_hours,
        )
        self.admin_trash = TrashRepository(
            self.cache_root / "trash",
            self.assets_root,
        )
        self.admin_imports = AdminVideoImportService(
            self.assets_root,
            self.cache_root,
        )
        self.admin = AdminService(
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
