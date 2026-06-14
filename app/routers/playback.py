from typing import Any, Dict, Optional

from fastapi import APIRouter, Body, HTTPException, Query, Request, Response

from app.services.playback_service import request_base_url_for_lan
from app.support.http import http_error, ranged_file_response


def create_router(service: Any) -> APIRouter:
    router = APIRouter()

    @router.get("/api/stream")
    async def stream_video(request: Request, file: str = "") -> Response:
        streamable = await service.playback.get_streamable_video(file)
        if not streamable:
            raise HTTPException(
                status_code=404, detail={"error": "Video not found in index"}
            )
        return ranged_file_response(
            request,
            streamable.path,
            streamable.size,
            streamable.media_type,
            streamable.cache_control,
            service.playback,
        )

    @router.get("/api/cast/devices")
    async def cast_devices(
        timeout: float = Query(2.0, ge=0.5, le=5.0)
    ) -> Dict[str, Any]:
        try:
            return {
                "devices": await service.playback.list_cast_devices(timeout=timeout)
            }
        except Exception as error:
            raise http_error(
                500,
                "Failed to discover cast devices",
                error,
                service.root_dir,
                service.assets_root,
            )

    @router.post("/api/cast/play")
    async def cast_play(
        request: Request,
        payload: Optional[Dict[str, Any]] = Body(default=None),
    ) -> Dict[str, Any]:
        payload = payload or {}
        source = await service.stat_indexed_video(str(payload.get("file") or ""))
        if not source:
            raise HTTPException(
                status_code=404, detail={"error": "Video not found in index"}
            )
        try:
            base_url = request_base_url_for_lan(
                request.headers.get("host") or "",
                request.url.scheme,
            )
            return await service.playback.play_on_cast_device(
                str(payload.get("deviceId") or ""),
                source,
                base_url,
                prefer_transcode=payload.get("mode") == "transcode",
            )
        except ValueError as error:
            raise HTTPException(status_code=404, detail={"error": str(error)})
        except Exception as error:
            raise http_error(
                500,
                "Failed to cast video",
                error,
                service.root_dir,
                service.assets_root,
            )

    return router
