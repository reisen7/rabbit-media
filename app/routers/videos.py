from typing import Any, Dict, Optional

from fastapi import APIRouter, Body, HTTPException, Query
from fastapi.responses import JSONResponse, Response

from app.support.http import http_error
from app.support.utils import create_bulk_job_status, parse_int


def create_router(service: Any) -> APIRouter:
    router = APIRouter()

    @router.get("/api/videos/count")
    async def videos_count() -> Dict[str, int]:
        return {"total": len(service.video_index)}

    @router.get("/api/videos")
    async def videos(
        page: int = Query(1, ge=1),
        limit: int = Query(20, ge=1, le=50),
        search: str = "",
        tag: str = "",
    ) -> Dict[str, Any]:
        try:
            return await service.get_videos_by_page(page, limit, search, tag)
        except Exception as error:
            raise http_error(
                500,
                "Failed to get videos",
                error,
                service.root_dir,
                service.assets_root,
            )

    @router.get("/api/tags")
    async def tags(limit: int = Query(180, ge=1, le=180)) -> Dict[str, Any]:
        try:
            return await service.get_tags(limit)
        except Exception as error:
            raise http_error(
                500, "Failed to get tags", error, service.root_dir, service.assets_root
            )

    @router.post("/api/videos/reindex")
    async def reindex_videos() -> Dict[str, Any]:
        try:
            await service.rebuild_video_index("manual")
            return {
                "message": "Index rebuilt",
                "total": len(service.video_index),
                "aiTags": create_bulk_job_status("ai-tags"),
            }
        except Exception as error:
            raise http_error(
                500, "Failed to reindex", error, service.root_dir, service.assets_root
            )

    @router.post("/api/videos/resolve")
    async def resolve_videos(
        payload: Optional[Dict[str, Any]] = Body(default=None),
    ) -> Dict[str, Any]:
        payload = payload or {}
        files = payload.get("files")
        return await service.resolve_videos(files if isinstance(files, list) else [])

    @router.post("/api/videos/recommend")
    async def recommend_videos(
        payload: Optional[Dict[str, Any]] = Body(default=None),
    ) -> Dict[str, Any]:
        payload = payload or {}
        watched = payload.get("watched")
        watched_list = watched if isinstance(watched, list) else [watched]
        limit = min(24, max(1, parse_int(payload.get("limit"), 8)))
        try:
            return await service.recommend_videos(watched_list, limit)
        except Exception as error:
            raise http_error(
                500,
                "Failed to get recommendations",
                error,
                service.root_dir,
                service.assets_root,
            )

    @router.post("/api/videos/similar")
    async def similar_videos(
        payload: Optional[Dict[str, Any]] = Body(default=None),
    ) -> Dict[str, Any]:
        payload = payload or {}
        watched = payload.get("watched")
        watched_list = watched if isinstance(watched, list) else [watched]
        limit = min(24, max(1, parse_int(payload.get("limit"), 8)))
        result = await service.similar_videos(
            str(payload.get("file") or ""), watched_list, limit
        )
        if result is None:
            raise HTTPException(
                status_code=404, detail={"error": "Video not found in index"}
            )
        return result

    @router.get("/api/videos/ai-tags")
    async def get_ai_tags(file: str = "") -> Dict[str, Any]:
        source = await service.stat_indexed_video(file)
        if not source:
            raise HTTPException(
                status_code=404, detail={"error": "Video not found in index"}
            )
        return service.ai_tag_state(source)

    @router.post("/api/videos/ai-tags")
    async def post_ai_tags(
        payload: Optional[Dict[str, Any]] = Body(default=None),
        file: str = "",
        force: str = "0",
    ) -> Response:
        payload = payload or {}
        source = await service.stat_indexed_video(
            file or str(payload.get("file") or "")
        )
        if not source:
            raise HTTPException(
                status_code=404, detail={"error": "Video not found in index"}
            )
        force_refresh = (
            force == "1" or payload.get("force") is True or payload.get("force") == "1"
        )
        state = await service.prepare_ai_tags(source, force=force_refresh)
        return JSONResponse(
            state, status_code=202 if state["status"] == "processing" else 200
        )

    @router.get("/api/cache/ai-tags")
    async def cache_ai_tags(file: str = "", force: str = "0") -> Response:
        target = service.resolve_cache_targets(file)
        videos = target["videos"]
        if not videos:
            raise HTTPException(
                status_code=404, detail={"error": "Video target not found in index"}
            )
        if target["exact"]:
            source = await service.stat_indexed_video(videos[0]["relativePath"])
            if not source:
                raise HTTPException(
                    status_code=404, detail={"error": "Video not found in index"}
                )
            state = await service.prepare_ai_tags(source, force=force == "1")
            state["cache"] = "ai-tags"
            return JSONResponse(
                state, status_code=202 if state["status"] == "processing" else 200
            )

        state = await service.start_ai_tag_cache_job(
            videos, force=force == "1", scope=target["scope"]
        )
        return JSONResponse(state, status_code=202 if state.get("running") else 200)

    @router.get("/api/cache/ai-tags/all")
    async def cache_ai_tags_all(
        status: str = "0", stop: str = "0", force: str = "0"
    ) -> Response:
        if status == "1":
            return JSONResponse(service.cache_job_status("aiTags"))
        if stop == "1":
            return JSONResponse(service.stop_cache_job("aiTags"))
        state = await service.start_ai_tag_cache_job(
            list(service.video_index), force=force == "1", scope="all"
        )
        return JSONResponse(state, status_code=202 if state.get("running") else 200)

    return router
