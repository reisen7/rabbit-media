from typing import Any, Dict, Optional

from fastapi import APIRouter, Body, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse

from app.models.admin_errors import (
    AdminAuthenticationError,
    AdminValidationError,
)
from app.support.http import bearer_token, http_error

EXPECTED_ADMIN_ERRORS = (HTTPException, AdminAuthenticationError, AdminValidationError)


def create_router(service: Any) -> APIRouter:
    router = APIRouter()

    @router.post("/api/admin/login")
    async def admin_login(
        payload: Optional[Dict[str, Any]] = Body(default=None),
    ) -> Dict[str, Any]:
        payload = payload or {}
        return await service.admin.login(
            str(payload.get("username") or ""), str(payload.get("password") or "")
        )

    @router.post("/api/admin/logout")
    async def admin_logout(request: Request) -> Dict[str, bool]:
        return await service.admin.logout(bearer_token(request))

    @router.get("/api/admin/me")
    async def admin_me(request: Request) -> Dict[str, Any]:
        return await service.admin.me(bearer_token(request))

    @router.post("/api/admin/password")
    async def admin_change_password(
        request: Request,
        payload: Optional[Dict[str, Any]] = Body(default=None),
    ) -> Dict[str, bool]:
        payload = payload or {}
        return await service.admin.change_password(
            bearer_token(request),
            str(payload.get("currentPassword") or ""),
            str(payload.get("newPassword") or ""),
        )

    @router.get("/api/admin/videos")
    async def admin_videos(
        request: Request,
        page: int = Query(1, ge=1),
        limit: int = Query(50, ge=1, le=100),
        search: str = "",
        tag: str = "",
    ) -> Dict[str, Any]:
        try:
            return await service.admin.list_videos(
                bearer_token(request), page, limit, search, tag
            )
        except EXPECTED_ADMIN_ERRORS:
            raise
        except Exception as error:
            raise http_error(
                500,
                "Failed to get admin videos",
                error,
                service.root_dir,
                service.assets_root,
            )

    @router.post("/api/admin/videos/reindex")
    async def admin_reindex_videos(request: Request) -> Dict[str, Any]:
        try:
            return await service.admin.rebuild_index(bearer_token(request))
        except EXPECTED_ADMIN_ERRORS:
            raise
        except Exception as error:
            raise http_error(
                500, "Failed to reindex", error, service.root_dir, service.assets_root
            )

    @router.post("/api/admin/videos/delete")
    async def admin_delete_videos(
        request: Request,
        payload: Optional[Dict[str, Any]] = Body(default=None),
    ) -> Dict[str, Any]:
        payload = payload or {}
        files = payload.get("files")
        relative_paths = (
            files if isinstance(files, list) else [str(payload.get("file") or "")]
        )
        try:
            return await service.admin.delete_videos(
                bearer_token(request), relative_paths
            )
        except FileNotFoundError:
            raise HTTPException(
                status_code=404, detail={"error": "Video not found in index"}
            )
        except EXPECTED_ADMIN_ERRORS:
            raise
        except Exception as error:
            raise http_error(
                500,
                "Failed to move videos to trash",
                error,
                service.root_dir,
                service.assets_root,
            )

    @router.post("/api/admin/videos/rename")
    async def admin_rename_video(
        request: Request,
        payload: Optional[Dict[str, Any]] = Body(default=None),
    ) -> Dict[str, Any]:
        payload = payload or {}
        relative_path = str(payload.get("relativePath") or "")
        new_name = str(payload.get("newName") or "")
        try:
            return await service.admin.rename_video(
                bearer_token(request), relative_path, new_name
            )
        except EXPECTED_ADMIN_ERRORS:
            raise
        except FileNotFoundError:
            raise HTTPException(
                status_code=404, detail={"error": "Video not found in index"}
            )
        except Exception as error:
            raise http_error(
                500,
                "Failed to rename video",
                error,
                service.root_dir,
                service.assets_root,
            )

    @router.post("/api/admin/import/upload")
    async def admin_import_upload(
        request: Request,
        filename: str = Query(..., min_length=1),
        targetDir: str = "imports",
    ) -> Dict[str, Any]:
        try:
            return await service.admin.import_upload(
                bearer_token(request),
                filename,
                targetDir,
                request.stream(),
            )
        except EXPECTED_ADMIN_ERRORS:
            raise
        except Exception as error:
            raise http_error(
                500,
                "Failed to upload video",
                error,
                service.root_dir,
                service.assets_root,
            )

    @router.post("/api/admin/import/page/parse")
    async def admin_import_parse_page(
        request: Request,
        payload: Optional[Dict[str, Any]] = Body(default=None),
    ) -> Dict[str, Any]:
        payload = payload or {}
        try:
            return await service.admin.parse_import_page(
                bearer_token(request), str(payload.get("url") or "")
            )
        except EXPECTED_ADMIN_ERRORS:
            raise
        except Exception as error:
            raise http_error(
                500,
                "Failed to parse page",
                error,
                service.root_dir,
                service.assets_root,
            )

    @router.post("/api/admin/import/magnet/parse")
    async def admin_import_parse_magnet(
        request: Request,
        payload: Optional[Dict[str, Any]] = Body(default=None),
    ) -> Dict[str, Any]:
        payload = payload or {}
        try:
            return await service.admin.parse_import_magnet(
                bearer_token(request),
                str(payload.get("magnet") or ""),
                trackers=payload.get("trackers"),
            )
        except EXPECTED_ADMIN_ERRORS:
            raise
        except Exception as error:
            raise http_error(
                500,
                "Failed to parse magnet link",
                error,
                service.root_dir,
                service.assets_root,
            )

    @router.post("/api/admin/import/url")
    async def admin_import_url(
        request: Request,
        payload: Optional[Dict[str, Any]] = Body(default=None),
    ) -> Dict[str, Any]:
        payload = payload or {}
        try:
            return await service.admin.submit_url_import(
                bearer_token(request),
                str(payload.get("url") or ""),
                str(payload.get("targetDir") or "imports"),
                str(payload.get("filename") or "") or None,
                str(payload.get("downloader") or "") or None,
            )
        except EXPECTED_ADMIN_ERRORS:
            raise
        except Exception as error:
            raise http_error(
                500,
                "Failed to submit URL import",
                error,
                service.root_dir,
                service.assets_root,
            )

    @router.post("/api/admin/import/magnet")
    async def admin_import_magnet(
        request: Request,
        payload: Optional[Dict[str, Any]] = Body(default=None),
    ) -> Dict[str, Any]:
        payload = payload or {}
        try:
            selected_indices = payload.get("selectedIndices") or payload.get(
                "selectedFiles"
            )
            if isinstance(selected_indices, list) and selected_indices:
                selected_indices = [int(i) for i in selected_indices]
            else:
                selected_indices = None
            return await service.admin.submit_magnet_import(
                bearer_token(request),
                str(payload.get("magnet") or ""),
                str(payload.get("targetDir") or "imports"),
                selected_indices,
                trackers=payload.get("trackers"),
            )
        except EXPECTED_ADMIN_ERRORS:
            raise
        except Exception as error:
            raise http_error(
                500,
                "Failed to submit magnet import",
                error,
                service.root_dir,
                service.assets_root,
            )

    @router.get("/api/admin/import/trackers")
    async def admin_import_trackers(request: Request) -> Dict[str, Any]:
        try:
            return await service.admin.list_tracker_sources(bearer_token(request))
        except EXPECTED_ADMIN_ERRORS:
            raise
        except Exception as error:
            raise http_error(
                500,
                "Failed to get tracker sources",
                error,
                service.root_dir,
                service.assets_root,
            )

    @router.post("/api/admin/import/trackers")
    async def admin_import_add_tracker(
        request: Request,
        payload: Optional[Dict[str, Any]] = Body(default=None),
    ) -> Dict[str, Any]:
        payload = payload or {}
        try:
            return await service.admin.add_tracker_source(
                bearer_token(request), str(payload.get("url") or "")
            )
        except EXPECTED_ADMIN_ERRORS:
            raise
        except Exception as error:
            raise http_error(
                500,
                "Failed to add tracker source",
                error,
                service.root_dir,
                service.assets_root,
            )

    @router.post("/api/admin/import/trackers/refresh")
    async def admin_import_refresh_trackers(request: Request) -> Dict[str, Any]:
        try:
            return await service.admin.refresh_tracker_sources(bearer_token(request))
        except EXPECTED_ADMIN_ERRORS:
            raise
        except Exception as error:
            raise http_error(
                500,
                "Failed to refresh tracker sources",
                error,
                service.root_dir,
                service.assets_root,
            )

    @router.delete("/api/admin/import/trackers/{source_id}")
    async def admin_import_delete_tracker(
        request: Request, source_id: str
    ) -> Dict[str, Any]:
        try:
            return await service.admin.remove_tracker_source(
                bearer_token(request), source_id
            )
        except EXPECTED_ADMIN_ERRORS:
            raise
        except Exception as error:
            raise http_error(
                500,
                "Failed to remove tracker source",
                error,
                service.root_dir,
                service.assets_root,
            )

    @router.post("/api/admin/import/jobs/{job_id}/pause")
    async def admin_import_pause_job(request: Request, job_id: str) -> Dict[str, Any]:
        try:
            return await service.admin.pause_import_job(bearer_token(request), job_id)
        except EXPECTED_ADMIN_ERRORS:
            raise
        except Exception as error:
            raise http_error(
                500,
                "Failed to pause import job",
                error,
                service.root_dir,
                service.assets_root,
            )

    @router.post("/api/admin/import/jobs/{job_id}/resume")
    async def admin_import_resume_job(request: Request, job_id: str) -> Dict[str, Any]:
        try:
            return await service.admin.resume_import_job(bearer_token(request), job_id)
        except EXPECTED_ADMIN_ERRORS:
            raise
        except Exception as error:
            raise http_error(
                500,
                "Failed to resume import job",
                error,
                service.root_dir,
                service.assets_root,
            )

    @router.post("/api/admin/import/jobs/{job_id}/cancel")
    async def admin_import_cancel_job(request: Request, job_id: str) -> Dict[str, Any]:
        try:
            return await service.admin.cancel_import_job(bearer_token(request), job_id)
        except EXPECTED_ADMIN_ERRORS:
            raise
        except Exception as error:
            raise http_error(
                500,
                "Failed to cancel import job",
                error,
                service.root_dir,
                service.assets_root,
            )

    @router.delete("/api/admin/import/jobs/{job_id}")
    async def admin_import_remove_job(request: Request, job_id: str) -> Dict[str, Any]:
        try:
            return await service.admin.remove_import_job(bearer_token(request), job_id)
        except EXPECTED_ADMIN_ERRORS:
            raise
        except Exception as error:
            raise http_error(
                500,
                "Failed to remove import job",
                error,
                service.root_dir,
                service.assets_root,
            )

    @router.get("/api/admin/import/jobs")
    async def admin_import_jobs(request: Request) -> Dict[str, Any]:
        try:
            return await service.admin.list_import_jobs(bearer_token(request))
        except EXPECTED_ADMIN_ERRORS:
            raise
        except Exception as error:
            raise http_error(
                500,
                "Failed to get import jobs",
                error,
                service.root_dir,
                service.assets_root,
            )

    @router.get("/api/admin/trash")
    async def admin_trash(
        request: Request,
        page: int = Query(1, ge=1),
        limit: int = Query(50, ge=1, le=100),
        search: str = "",
    ) -> Dict[str, Any]:
        try:
            return await service.admin.list_trash(
                bearer_token(request), page, limit, search
            )
        except EXPECTED_ADMIN_ERRORS:
            raise
        except Exception as error:
            raise http_error(
                500,
                "Failed to get trash",
                error,
                service.root_dir,
                service.assets_root,
            )

    @router.post("/api/admin/trash/restore")
    async def admin_restore_trash(
        request: Request,
        payload: Optional[Dict[str, Any]] = Body(default=None),
    ) -> Dict[str, Any]:
        payload = payload or {}
        ids = payload.get("ids")
        item_ids = ids if isinstance(ids, list) else [str(payload.get("id") or "")]
        try:
            return await service.admin.restore_trash_items(
                bearer_token(request), item_ids
            )
        except EXPECTED_ADMIN_ERRORS:
            raise
        except Exception as error:
            raise http_error(
                500,
                "Failed to restore trash items",
                error,
                service.root_dir,
                service.assets_root,
            )

    @router.post("/api/admin/trash/delete")
    async def admin_delete_trash(
        request: Request,
        payload: Optional[Dict[str, Any]] = Body(default=None),
    ) -> Dict[str, Any]:
        payload = payload or {}
        ids = payload.get("ids")
        item_ids = ids if isinstance(ids, list) else [str(payload.get("id") or "")]
        try:
            return await service.admin.delete_trash_items(
                bearer_token(request), item_ids
            )
        except EXPECTED_ADMIN_ERRORS:
            raise
        except Exception as error:
            raise http_error(
                500,
                "Failed to delete trash items",
                error,
                service.root_dir,
                service.assets_root,
            )

    @router.get("/api/admin/videos/status")
    async def admin_video_status(
        request: Request, file: str = "", lang: Optional[str] = None
    ) -> Dict[str, Any]:
        try:
            return await service.admin.video_status(bearer_token(request), file, lang)
        except FileNotFoundError:
            raise HTTPException(
                status_code=404, detail={"error": "Video not found in index"}
            )
        except EXPECTED_ADMIN_ERRORS:
            raise
        except Exception as error:
            raise http_error(
                500,
                "Failed to get video status",
                error,
                service.root_dir,
                service.assets_root,
            )

    @router.get("/api/admin/videos/transcode/status")
    async def admin_transcode_status(
        request: Request, file: str = ""
    ) -> Dict[str, Any]:
        try:
            return await service.admin.transcode_status(bearer_token(request), file)
        except FileNotFoundError:
            raise HTTPException(
                status_code=404, detail={"error": "Video not found in index"}
            )
        except EXPECTED_ADMIN_ERRORS:
            raise
        except Exception as error:
            raise http_error(
                500,
                "Failed to get transcode status",
                error,
                service.root_dir,
                service.assets_root,
            )

    @router.post("/api/admin/videos/transcode/prepare")
    async def admin_transcode_prepare(
        request: Request,
        payload: Optional[Dict[str, Any]] = Body(default=None),
        file: str = "",
    ) -> Response:
        payload = payload or {}
        try:
            state = await service.admin.prepare_transcode(
                bearer_token(request), file or str(payload.get("file") or "")
            )
            status_code = 202 if state["active"] and state["status"] != "ready" else 200
            return JSONResponse(state, status_code=status_code)
        except FileNotFoundError:
            raise HTTPException(
                status_code=404, detail={"error": "Video not found in index"}
            )
        except EXPECTED_ADMIN_ERRORS:
            raise
        except Exception as error:
            raise http_error(
                500,
                "Failed to prepare transcode",
                error,
                service.root_dir,
                service.assets_root,
            )

    @router.get("/api/admin/videos/subtitles")
    async def admin_subtitle_state(
        request: Request, file: str = "", lang: Optional[str] = None
    ) -> Dict[str, Any]:
        try:
            return await service.admin.subtitle_state(bearer_token(request), file, lang)
        except FileNotFoundError:
            raise HTTPException(
                status_code=404, detail={"error": "Video not found in index"}
            )
        except EXPECTED_ADMIN_ERRORS:
            raise
        except Exception as error:
            raise http_error(
                500,
                "Failed to get subtitles",
                error,
                service.root_dir,
                service.assets_root,
            )

    @router.post("/api/admin/videos/subtitles/prepare")
    async def admin_subtitles_prepare(
        request: Request,
        payload: Optional[Dict[str, Any]] = Body(default=None),
        file: str = "",
        lang: Optional[str] = None,
    ) -> Response:
        payload = payload or {}
        force = payload.get("force") is True or payload.get("force") == "1"
        try:
            state = await service.admin.prepare_subtitles(
                bearer_token(request),
                file or str(payload.get("file") or ""),
                lang or payload.get("lang"),
                force=force,
            )
            return JSONResponse(
                state, status_code=202 if state["status"] == "processing" else 200
            )
        except FileNotFoundError:
            raise HTTPException(
                status_code=404, detail={"error": "Video not found in index"}
            )
        except EXPECTED_ADMIN_ERRORS:
            raise
        except Exception as error:
            raise http_error(
                500,
                "Failed to prepare subtitles",
                error,
                service.root_dir,
                service.assets_root,
            )

    @router.get("/api/admin/videos/ai-tags")
    async def admin_ai_tag_state(request: Request, file: str = "") -> Dict[str, Any]:
        try:
            return await service.admin.ai_tag_state(bearer_token(request), file)
        except FileNotFoundError:
            raise HTTPException(
                status_code=404, detail={"error": "Video not found in index"}
            )
        except EXPECTED_ADMIN_ERRORS:
            raise
        except Exception as error:
            raise http_error(
                500,
                "Failed to get AI tags",
                error,
                service.root_dir,
                service.assets_root,
            )

    @router.post("/api/admin/videos/ai-tags")
    async def admin_prepare_ai_tags(
        request: Request,
        payload: Optional[Dict[str, Any]] = Body(default=None),
        file: str = "",
        force: str = "0",
    ) -> Response:
        payload = payload or {}
        force_refresh = (
            force == "1" or payload.get("force") is True or payload.get("force") == "1"
        )
        try:
            state = await service.admin.prepare_ai_tags(
                bearer_token(request),
                file or str(payload.get("file") or ""),
                force=force_refresh,
            )
            return JSONResponse(
                state, status_code=202 if state["status"] == "processing" else 200
            )
        except FileNotFoundError:
            raise HTTPException(
                status_code=404, detail={"error": "Video not found in index"}
            )
        except EXPECTED_ADMIN_ERRORS:
            raise
        except Exception as error:
            raise http_error(
                500,
                "Failed to prepare AI tags",
                error,
                service.root_dir,
                service.assets_root,
            )

    return router
