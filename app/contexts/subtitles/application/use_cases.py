from typing import Any, Dict, Optional

from app.contexts.subtitles.infrastructure.subtitle_service import SubtitleService


class SubtitleUseCases:
    def __init__(self, subtitle_service: SubtitleService) -> None:
        self.subtitle_service = subtitle_service

    async def get_state(self, source: Dict[str, Any], language: Optional[str]) -> Dict[str, Any]:
        return await self.subtitle_service.get_state(source, language)

    async def prepare(self, source: Dict[str, Any], language: Optional[str], force: bool = False) -> Dict[str, Any]:
        return await self.subtitle_service.prepare(source, language, force=force)

    def health_summary(self) -> Dict[str, Any]:
        return {
            "activeJobs": len(self.subtitle_service.jobs),
            "generator": "embedded_auto_ai_subtitle",
            "device": self.subtitle_service.device,
            "targetLanguage": self.subtitle_service.target_language,
            "translationEnabled": True,
        }
