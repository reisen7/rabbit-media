from pathlib import Path
from typing import Any, Callable, Dict

from app.contexts.thumbnails.infrastructure.thumbnail_service import ThumbnailService


class ThumbnailUseCases:
    def __init__(
        self,
        thumbnail_service: ThumbnailService,
        codec_cache_provider: Callable[[], Dict[str, Dict[str, Any]]],
    ) -> None:
        self.thumbnail_service = thumbnail_service
        self.codec_cache_provider = codec_cache_provider

    async def ensure_thumbnail(self, source: Dict[str, Any]) -> Path:
        return await self.thumbnail_service.ensure_thumbnail(source, self.codec_cache_provider())
