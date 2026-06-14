import asyncio
from typing import Any, AsyncIterable, Dict, List, Optional, Protocol

from app.models.admin_errors import (
    AdminAuthenticationError,
    AdminValidationError,
)
from app.models.admin import AdminPrincipal, AdminSession
from app.support.utils import create_bulk_job_status


class AdminRepository(Protocol):
    def initialize(self, initial_username: str, initial_password: str) -> None: ...

    def purge_expired_sessions(self) -> None: ...

    def verify_password(self, username: str, password: str) -> bool: ...

    def create_session(self, username: str) -> AdminSession: ...

    def get_session(self, token: str) -> Optional[AdminSession]: ...

    def delete_session(self, token: str) -> None: ...

    def update_password(self, username: str, new_password: str) -> None: ...


class AdminCatalog(Protocol):
    video_index: List[Dict[str, Any]]
    index_status: Dict[str, Any]
    cache_jobs: Dict[str, Any]

    async def get_videos_by_page(
        self, page: int, limit: int, search: str = "", tag: str = ""
    ) -> Dict[str, Any]: ...

    async def rebuild_video_index(
        self, reason: str = "manual"
    ) -> List[Dict[str, Any]]: ...

    async def remove_indexed_videos(
        self, relative_paths: List[str], reason: str = "admin-delete"
    ) -> Dict[str, Any]: ...

    async def rename_indexed_video(
        self, relative_path: str, new_name: str
    ) -> Optional[Dict[str, Any]]: ...

    async def restore_indexed_videos(
        self, relative_paths: List[str], reason: str = "admin-restore"
    ) -> Dict[str, Any]: ...

    async def stat_indexed_video(
        self, relative_path: str
    ) -> Optional[Dict[str, Any]]: ...

    def ai_tag_state(self, source: Dict[str, Any]) -> Dict[str, Any]: ...

    async def prepare_ai_tags(
        self, source: Dict[str, Any], force: bool = False
    ) -> Dict[str, Any]: ...


class AdminTranscoding(Protocol):
    async def get_cache_state(self, source: Dict[str, Any]) -> Dict[str, Any]: ...

    def start_playable_transcode(self, source: Dict[str, Any]) -> None: ...


class AdminSubtitles(Protocol):
    async def get_state(
        self, source: Dict[str, Any], language: Optional[str]
    ) -> Dict[str, Any]: ...

    async def prepare(
        self, source: Dict[str, Any], language: Optional[str], force: bool = False
    ) -> Dict[str, Any]: ...


class AdminTrash(Protocol):
    def ensure_trash_dir(self) -> None: ...

    def count(self) -> int: ...

    def list_items(self, page: int, limit: int, search: str = "") -> Dict[str, Any]: ...

    def move_to_trash(self, sources: List[Dict[str, Any]]) -> Dict[str, Any]: ...

    def restore_items(self, item_ids: List[str]) -> Dict[str, Any]: ...

    def delete_items(self, item_ids: List[str]) -> Dict[str, Any]: ...


class AdminVideoImports(Protocol):
    async def save_upload(
        self,
        filename: str,
        target_dir: str,
        chunks: AsyncIterable[bytes],
    ) -> Dict[str, Any]: ...

    def parse_page(self, page_url: str) -> Dict[str, Any]: ...

    def parse_magnet(
        self, magnet: str, trackers: Optional[List[str]] = None
    ) -> Dict[str, Any]: ...

    def create_url_job(
        self,
        url: str,
        target_dir: str,
        filename: Optional[str] = None,
        downloader: Optional[str] = None,
    ) -> Dict[str, Any]: ...

    def run_url_job(self, job_id: str) -> Dict[str, Any]: ...

    def create_magnet_job(
        self,
        magnet: str,
        target_dir: str,
        selected_indices: Optional[List[int]] = None,
        trackers: Optional[List[str]] = None,
    ) -> Dict[str, Any]: ...

    def run_magnet_job(self, job_id: str) -> Dict[str, Any]: ...

    def pause_job(self, job_id: str) -> Dict[str, Any]: ...

    def resume_job(self, job_id: str) -> Dict[str, Any]: ...

    def cancel_job(self, job_id: str) -> Dict[str, Any]: ...

    def remove_job(self, job_id: str) -> Dict[str, Any]: ...

    def list_jobs(self, limit: int = 50) -> Dict[str, Any]: ...

    def get_job(self, job_id: str) -> Optional[Dict[str, Any]]: ...


class AdminService:
    """Administrator authentication and management orchestration."""

    def __init__(
        self,
        repository: AdminRepository,
        catalog: AdminCatalog,
        transcoding: AdminTranscoding,
        subtitles: AdminSubtitles,
        trash: AdminTrash,
        imports: AdminVideoImports,
        initial_username: str,
        initial_password: str,
    ) -> None:
        self.repository = repository
        self.catalog = catalog
        self.transcoding = transcoding
        self.subtitles = subtitles
        self.trash = trash
        self.imports = imports
        self.initial_username = initial_username
        self.initial_password = initial_password

    async def initialize(self) -> None:
        await asyncio.to_thread(
            self.repository.initialize, self.initial_username, self.initial_password
        )
        await asyncio.to_thread(self.repository.purge_expired_sessions)
        await asyncio.to_thread(self.trash.ensure_trash_dir)

    async def login(self, username: str, password: str) -> Dict[str, Any]:
        username = username.strip()
        if not username or not password:
            raise AdminAuthenticationError("Invalid administrator credentials")
        verified = await asyncio.to_thread(
            self.repository.verify_password, username, password
        )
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

    async def change_password(
        self, token: str, current_password: str, new_password: str
    ) -> Dict[str, bool]:
        principal = await self.require_session(token)
        if len(new_password) < 4:
            raise AdminValidationError("New password must be at least 4 characters")
        verified = await asyncio.to_thread(
            self.repository.verify_password, principal.username, current_password
        )
        if not verified:
            raise AdminAuthenticationError("Current password is incorrect")
        await asyncio.to_thread(
            self.repository.update_password, principal.username, new_password
        )
        return {"ok": True}

    async def list_videos(
        self, token: str, page: int, limit: int, search: str = "", tag: str = ""
    ) -> Dict[str, Any]:
        await self.require_session(token)
        data, trash_total = await asyncio.gather(
            self.catalog.get_videos_by_page(page, limit, search, tag),
            asyncio.to_thread(self.trash.count),
        )
        return {
            **data,
            "index": self.catalog.index_status,
            "cacheJobs": self.catalog.cache_jobs,
            "trash": {"total": trash_total},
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

    async def video_status(
        self, token: str, relative_path: str, language: Optional[str]
    ) -> Dict[str, Any]:
        await self.require_session(token)
        source = await self._source_or_error(relative_path)
        transcode_state, subtitle_state = await asyncio.gather(
            self.transcoding.get_cache_state(source),
            self.subtitles.get_state(source, language),
        )
        return {
            "video": await self.catalog.get_videos_by_page(
                1, 1, source["indexedVideo"]["relativePath"], ""
            ),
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

    async def subtitle_state(
        self, token: str, relative_path: str, language: Optional[str]
    ) -> Dict[str, Any]:
        await self.require_session(token)
        source = await self._source_or_error(relative_path)
        return self._admin_subtitle_state(
            await self.subtitles.get_state(source, language)
        )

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

    async def prepare_ai_tags(
        self, token: str, relative_path: str, force: bool = False
    ) -> Dict[str, Any]:
        await self.require_session(token)
        source = await self._source_or_error(relative_path)
        return await self.catalog.prepare_ai_tags(source, force=force)

    async def rename_video(
        self, token: str, relative_path: str, new_name: str
    ) -> Dict[str, Any]:
        await self.require_session(token)
        if not relative_path or not new_name or not new_name.strip():
            raise AdminValidationError("Video path and new name are required")
        result = await self.catalog.rename_indexed_video(
            relative_path, new_name.strip()
        )
        if not result:
            raise FileNotFoundError("Video not found in index")
        return {"video": result}

    async def delete_videos(
        self, token: str, relative_paths: List[str]
    ) -> Dict[str, Any]:
        await self.require_session(token)
        paths = self._clean_unique_values(relative_paths)
        if not paths:
            raise AdminValidationError("Select at least one video")

        sources = []
        errors = []
        for relative_path in paths:
            source = await self.catalog.stat_indexed_video(relative_path)
            if not source:
                errors.append(
                    {"relativePath": relative_path, "error": "Video not found in index"}
                )
                continue
            sources.append(source)

        if not sources:
            raise FileNotFoundError("Video not found in index")

        trash_result = await asyncio.to_thread(self.trash.move_to_trash, sources)
        moved_items = list(trash_result.get("items") or [])
        errors.extend(list(trash_result.get("errors") or []))
        if moved_items:
            await self.catalog.remove_indexed_videos(
                [item["relativePath"] for item in moved_items], "admin-trash"
            )
        trash_total = trash_result.get("total")
        if trash_total is None:
            trash_total = await asyncio.to_thread(self.trash.count)
        return {
            "deleted": len(moved_items),
            "items": moved_items,
            "errors": errors,
            "index": self.catalog.index_status,
            "trash": {"total": int(trash_total or 0)},
        }

    async def list_trash(
        self, token: str, page: int, limit: int, search: str = ""
    ) -> Dict[str, Any]:
        await self.require_session(token)
        return await asyncio.to_thread(self.trash.list_items, page, limit, search)

    async def restore_trash_items(
        self, token: str, item_ids: List[str]
    ) -> Dict[str, Any]:
        await self.require_session(token)
        ids = self._clean_unique_values(item_ids)
        if not ids:
            raise AdminValidationError("Select at least one trash item")
        trash_result = await asyncio.to_thread(self.trash.restore_items, ids)
        restored_items = list(trash_result.get("items") or [])
        if restored_items:
            await self.catalog.restore_indexed_videos(
                [item["relativePath"] for item in restored_items], "admin-restore"
            )
        return {
            "restored": len(restored_items),
            "items": restored_items,
            "errors": list(trash_result.get("errors") or []),
            "index": self.catalog.index_status,
            "trash": {"total": int(trash_result.get("total") or 0)},
        }

    async def delete_trash_items(
        self, token: str, item_ids: List[str]
    ) -> Dict[str, Any]:
        await self.require_session(token)
        ids = self._clean_unique_values(item_ids)
        if not ids:
            raise AdminValidationError("Select at least one trash item")
        trash_result = await asyncio.to_thread(self.trash.delete_items, ids)
        deleted_items = list(trash_result.get("items") or [])
        return {
            "deleted": len(deleted_items),
            "items": deleted_items,
            "errors": list(trash_result.get("errors") or []),
            "trash": {"total": int(trash_result.get("total") or 0)},
        }

    async def import_upload(
        self,
        token: str,
        filename: str,
        target_dir: str,
        chunks: AsyncIterable[bytes],
    ) -> Dict[str, Any]:
        await self.require_session(token)
        if not filename:
            raise AdminValidationError("Filename is required")
        try:
            item = await self.imports.save_upload(filename, target_dir, chunks)
        except ValueError as error:
            raise AdminValidationError(str(error))
        await self.catalog.rebuild_video_index("admin-import-upload")
        return {
            "status": "ready",
            "item": item,
            "total": len(self.catalog.video_index),
            "index": self.catalog.index_status,
        }

    async def parse_import_page(self, token: str, page_url: str) -> Dict[str, Any]:
        await self.require_session(token)
        try:
            return await asyncio.to_thread(self.imports.parse_page, page_url)
        except ValueError as error:
            raise AdminValidationError(str(error))

    async def parse_import_magnet(
        self, token: str, magnet: str, trackers: Optional[List[str]] = None
    ) -> Dict[str, Any]:
        await self.require_session(token)
        try:
            result = await asyncio.to_thread(
                self.imports.parse_magnet, magnet, trackers=trackers
            )
        except ValueError as error:
            raise AdminValidationError(str(error))
        return result

    async def submit_url_import(
        self,
        token: str,
        url: str,
        target_dir: str,
        filename: Optional[str] = None,
        downloader: Optional[str] = None,
    ) -> Dict[str, Any]:
        await self.require_session(token)
        try:
            job = await asyncio.to_thread(
                self.imports.create_url_job, url, target_dir, filename, downloader
            )
        except ValueError as error:
            raise AdminValidationError(str(error))
        asyncio.create_task(self._run_import_job(job["id"], "url"))
        return {"job": job}

    async def submit_magnet_import(
        self,
        token: str,
        magnet: str,
        target_dir: str,
        selected_indices: Optional[List[int]] = None,
        trackers: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        await self.require_session(token)
        try:
            job = await asyncio.to_thread(
                self.imports.create_magnet_job,
                magnet,
                target_dir,
                selected_indices,
                trackers=trackers,
            )
        except ValueError as error:
            raise AdminValidationError(str(error))
        asyncio.create_task(self._run_import_job(job["id"], "magnet"))
        return {"job": job}

    async def list_import_jobs(self, token: str) -> Dict[str, Any]:
        await self.require_session(token)
        data = await asyncio.to_thread(self.imports.list_jobs)
        return {
            **data,
            "total": len(self.catalog.video_index),
            "index": self.catalog.index_status,
        }

    async def list_tracker_sources(self, token: str) -> Dict[str, Any]:
        await self.require_session(token)
        return await asyncio.to_thread(self.imports.get_tracker_sources)

    async def add_tracker_source(self, token: str, url: str) -> Dict[str, Any]:
        await self.require_session(token)
        try:
            return await asyncio.to_thread(self.imports.add_tracker_source, url)
        except ValueError as error:
            raise AdminValidationError(str(error))

    async def remove_tracker_source(self, token: str, source_id: str) -> Dict[str, Any]:
        await self.require_session(token)
        return await asyncio.to_thread(self.imports.remove_tracker_source, source_id)

    async def refresh_tracker_sources(self, token: str) -> Dict[str, Any]:
        await self.require_session(token)
        results = await asyncio.to_thread(self.imports.refresh_tracker_sources)
        return {"sources": results}

    async def pause_import_job(self, token: str, job_id: str) -> Dict[str, Any]:
        await self.require_session(token)
        try:
            return await asyncio.to_thread(self.imports.pause_job, job_id)
        except ValueError as error:
            raise AdminValidationError(str(error))

    async def resume_import_job(self, token: str, job_id: str) -> Dict[str, Any]:
        await self.require_session(token)
        try:
            return await asyncio.to_thread(self.imports.resume_job, job_id)
        except ValueError as error:
            raise AdminValidationError(str(error))

    async def cancel_import_job(self, token: str, job_id: str) -> Dict[str, Any]:
        await self.require_session(token)
        try:
            return await asyncio.to_thread(self.imports.cancel_job, job_id)
        except ValueError as error:
            raise AdminValidationError(str(error))

    async def remove_import_job(self, token: str, job_id: str) -> Dict[str, Any]:
        await self.require_session(token)
        try:
            return await asyncio.to_thread(self.imports.remove_job, job_id)
        except ValueError as error:
            raise AdminValidationError(str(error))

    async def _run_import_job(self, job_id: str, job_type: str) -> None:
        if job_type == "url":
            job = await asyncio.to_thread(self.imports.run_url_job, job_id)
        else:
            job = await asyncio.to_thread(self.imports.run_magnet_job, job_id)
        if job.get("status") == "completed":
            try:
                await self.catalog.rebuild_video_index(f"admin-import-{job_type}")
            except Exception:
                pass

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

    def _clean_unique_values(self, values: List[str]) -> List[str]:
        cleaned = []
        seen = set()
        for value in values:
            if not isinstance(value, str):
                continue
            text = value.strip()
            if not text or text in seen:
                continue
            seen.add(text)
            cleaned.append(text)
        return cleaned
