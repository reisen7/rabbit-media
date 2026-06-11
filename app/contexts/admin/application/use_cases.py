import asyncio
from typing import Any, Dict, List, Optional, Protocol

from app.contexts.admin.domain.errors import AdminAuthenticationError, AdminValidationError
from app.contexts.admin.domain.models import AdminPrincipal, AdminSession
from app.support.utils import create_bulk_job_status


class AdminRepository(Protocol):
    def initialize(self, initial_username: str, initial_password: str) -> None:
        ...

    def purge_expired_sessions(self) -> None:
        ...

    def verify_password(self, username: str, password: str) -> bool:
        ...

    def create_session(self, username: str) -> AdminSession:
        ...

    def get_session(self, token: str) -> Optional[AdminSession]:
        ...

    def delete_session(self, token: str) -> None:
        ...

    def update_password(self, username: str, new_password: str) -> None:
        ...


class AdminCatalog(Protocol):
    video_index: List[Dict[str, Any]]
    index_status: Dict[str, Any]
    cache_jobs: Dict[str, Any]

    async def get_videos_by_page(self, page: int, limit: int, search: str = "", tag: str = "") -> Dict[str, Any]:
        ...

    async def rebuild_video_index(self, reason: str = "manual") -> List[Dict[str, Any]]:
        ...

    async def stat_indexed_video(self, relative_path: str) -> Optional[Dict[str, Any]]:
        ...

    def ai_tag_state(self, source: Dict[str, Any]) -> Dict[str, Any]:
        ...

    async def prepare_ai_tags(self, source: Dict[str, Any], force: bool = False) -> Dict[str, Any]:
        ...


class AdminTranscoding(Protocol):
    async def get_cache_state(self, source: Dict[str, Any]) -> Dict[str, Any]:
        ...

    def start_playable_transcode(self, source: Dict[str, Any]) -> None:
        ...


class AdminSubtitles(Protocol):
    async def get_state(self, source: Dict[str, Any], language: Optional[str]) -> Dict[str, Any]:
        ...

    async def prepare(self, source: Dict[str, Any], language: Optional[str], force: bool = False) -> Dict[str, Any]:
        ...


class AdminUseCases:
    """Administrator authentication and management orchestration."""

    def __init__(
        self,
        repository: AdminRepository,
        catalog: AdminCatalog,
        transcoding: AdminTranscoding,
        subtitles: AdminSubtitles,
        initial_username: str,
        initial_password: str,
    ) -> None:
        self.repository = repository
        self.catalog = catalog
        self.transcoding = transcoding
        self.subtitles = subtitles
        self.initial_username = initial_username
        self.initial_password = initial_password

    async def initialize(self) -> None:
        await asyncio.to_thread(self.repository.initialize, self.initial_username, self.initial_password)
        await asyncio.to_thread(self.repository.purge_expired_sessions)

    async def login(self, username: str, password: str) -> Dict[str, Any]:
        username = username.strip()
        if not username or not password:
            raise AdminAuthenticationError("Invalid administrator credentials")
        verified = await asyncio.to_thread(self.repository.verify_password, username, password)
        if not verified:
            raise AdminAuthenticationError("Invalid administrator credentials")
        session = await asyncio.to_thread(self.repository.create_session, username)
        return {
            "token": session.token,
            "expiresAt": session.expires_at,
            "user": {"username": session.username},
        }

    async def logout(self, token: str) -> Dict[str, bool]:
        if token:
            await asyncio.to_thread(self.repository.delete_session, token)
        return {"ok": True}

    async def me(self, token: str) -> Dict[str, Any]:
        principal = await self.require_session(token)
        return {"user": {"username": principal.username}}

    async def change_password(self, token: str, current_password: str, new_password: str) -> Dict[str, bool]:
        principal = await self.require_session(token)
        if len(new_password) < 4:
            raise AdminValidationError("New password must be at least 4 characters")
        verified = await asyncio.to_thread(self.repository.verify_password, principal.username, current_password)
        if not verified:
            raise AdminAuthenticationError("Current password is incorrect")
        await asyncio.to_thread(self.repository.update_password, principal.username, new_password)
        return {"ok": True}

    async def list_videos(self, token: str, page: int, limit: int, search: str = "", tag: str = "") -> Dict[str, Any]:
        await self.require_session(token)
        data = await self.catalog.get_videos_by_page(page, limit, search, tag)
        return {
            **data,
            "index": self.catalog.index_status,
            "cacheJobs": self.catalog.cache_jobs,
        }

    async def rebuild_index(self, token: str) -> Dict[str, Any]:
        await self.require_session(token)
        await self.catalog.rebuild_video_index("admin")
        return {
            "message": "Index rebuilt",
            "total": len(self.catalog.video_index),
            "index": self.catalog.index_status,
            "aiTags": create_bulk_job_status("ai-tags"),
        }

    async def video_status(self, token: str, relative_path: str, language: Optional[str]) -> Dict[str, Any]:
        await self.require_session(token)
        source = await self._source_or_error(relative_path)
        transcode_state, subtitle_state = await asyncio.gather(
            self.transcoding.get_cache_state(source),
            self.subtitles.get_state(source, language),
        )
        return {
            "video": await self.catalog.get_videos_by_page(1, 1, source["indexedVideo"]["relativePath"], ""),
            "relativePath": source["indexedVideo"]["relativePath"],
            "transcode": self._admin_transcode_state(transcode_state),
            "subtitles": self._admin_subtitle_state(subtitle_state),
            "aiTags": self.catalog.ai_tag_state(source),
        }

    async def transcode_status(self, token: str, relative_path: str) -> Dict[str, Any]:
        await self.require_session(token)
        source = await self._source_or_error(relative_path)
        state = await self.transcoding.get_cache_state(source)
        return self._admin_transcode_state(state)

    async def prepare_transcode(self, token: str, relative_path: str) -> Dict[str, Any]:
        await self.require_session(token)
        source = await self._source_or_error(relative_path)
        state = await self.transcoding.get_cache_state(source)
        if state["status"] != "ready" and not state["active"]:
            self.transcoding.start_playable_transcode(source)
            state = await self.transcoding.get_cache_state(source)
        return self._admin_transcode_state(state)

    async def subtitle_state(self, token: str, relative_path: str, language: Optional[str]) -> Dict[str, Any]:
        await self.require_session(token)
        source = await self._source_or_error(relative_path)
        return self._admin_subtitle_state(await self.subtitles.get_state(source, language))

    async def prepare_subtitles(
        self,
        token: str,
        relative_path: str,
        language: Optional[str],
        force: bool = False,
    ) -> Dict[str, Any]:
        await self.require_session(token)
        source = await self._source_or_error(relative_path)
        state = await self.subtitles.prepare(source, language, force=force)
        return self._admin_subtitle_state(state)

    async def ai_tag_state(self, token: str, relative_path: str) -> Dict[str, Any]:
        await self.require_session(token)
        source = await self._source_or_error(relative_path)
        return self.catalog.ai_tag_state(source)

    async def prepare_ai_tags(self, token: str, relative_path: str, force: bool = False) -> Dict[str, Any]:
        await self.require_session(token)
        source = await self._source_or_error(relative_path)
        return await self.catalog.prepare_ai_tags(source, force=force)

    async def require_session(self, token: str) -> AdminPrincipal:
        if not token:
            raise AdminAuthenticationError("Administrator login required")
        session = await asyncio.to_thread(self.repository.get_session, token)
        if not session:
            raise AdminAuthenticationError("Administrator login required")
        return AdminPrincipal(username=session.username)

    async def _source_or_error(self, relative_path: str) -> Dict[str, Any]:
        source = await self.catalog.stat_indexed_video(relative_path)
        if not source:
            raise FileNotFoundError("Video not found in index")
        return source

    def _admin_transcode_state(self, state: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "status": state["status"],
            "active": state["active"],
            "size": state["size"],
            "seekable": state["status"] == "ready",
        }

    def _admin_subtitle_state(self, state: Dict[str, Any]) -> Dict[str, Any]:
        data = dict(state)
        if "cues" in data:
            data["cueCount"] = len(data.get("cues") or [])
            data.pop("cues", None)
        return data
