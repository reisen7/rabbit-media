from typing import Any, Dict, Optional

from fastapi import APIRouter, Body, HTTPException, Response
from fastapi.responses import JSONResponse

from app.support.http import http_error


def create_router(service: Any) -> APIRouter:
    router = APIRouter()

    @router.get("/api/subtitles")
    async def subtitles(file: str = "", lang: Optional[str] = None) -> Dict[str, Any]:
        source = await service.stat_indexed_video(file)
        if not source:
            raise HTTPException(
                status_code=404, detail={"error": "Video not found in index"}
            )
        try:
            return await service.subtitles.get_state(source, lang)
        except Exception as error:
            raise http_error(
                500,
                "Failed to get subtitles",
                error,
                service.root_dir,
                service.assets_root,
            )

    @router.post("/api/subtitles/prepare")
    async def subtitles_prepare(
        payload: Optional[Dict[str, Any]] = Body(default=None),
        file: str = "",
        lang: Optional[str] = None,
    ) -> Response:
        payload = payload or {}
        source = await service.stat_indexed_video(
            file or str(payload.get("file") or "")
        )
        if not source:
            raise HTTPException(
                status_code=404, detail={"error": "Video not found in index"}
            )
        try:
            state = await service.subtitles.prepare(source, lang)
            return JSONResponse(
                state, status_code=202 if state["status"] == "processing" else 200
            )
        except Exception as error:
            raise http_error(
                500,
                "Failed to prepare subtitles",
                error,
                service.root_dir,
                service.assets_root,
            )

    @router.get("/api/cache/subtitles")
    async def cache_subtitles(
        file: str = "", force: str = "0", lang: Optional[str] = None
    ) -> Response:
        target = service.resolve_cache_targets(file)
        videos = target["videos"]
        if not videos:
            raise HTTPException(
                status_code=404, detail={"error": "Video target not found in index"}
            )
        if not target["exact"]:
            state = await service.start_subtitle_cache_job(
                videos,
                force=force == "1",
                scope=target["scope"],
                language=lang,
            )
            return JSONResponse(state, status_code=202 if state.get("running") else 200)

        source = await service.stat_indexed_video(videos[0]["relativePath"])
        if not source:
            raise HTTPException(
                status_code=404, detail={"error": "Video not found in index"}
            )
        try:
            state = await service.subtitles.prepare(source, lang, force=force == "1")
            state["cache"] = "subtitles"
            if "cues" in state:
                state["cueCount"] = len(state.get("cues") or [])
                state.pop("cues", None)
            return JSONResponse(
                state, status_code=202 if state["status"] == "processing" else 200
            )
        except Exception as error:
            raise http_error(
                500,
                "Failed to generate subtitle cache",
                error,
                service.root_dir,
                service.assets_root,
            )

    @router.get("/api/cache/subtitles/all")
    async def cache_subtitles_all(
        status: str = "0",
        stop: str = "0",
        force: str = "0",
        lang: Optional[str] = None,
    ) -> Response:
        if status == "1":
            return JSONResponse(service.cache_job_status("subtitles"))
        if stop == "1":
            return JSONResponse(service.stop_cache_job("subtitles"))
        state = await service.start_subtitle_cache_job(
            list(service.video_index),
            force=force == "1",
            scope="all",
            language=lang,
        )
        return JSONResponse(state, status_code=202 if state.get("running") else 200)

    return router
