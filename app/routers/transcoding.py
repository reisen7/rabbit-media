from typing import Any, Dict, Optional

from fastapi import APIRouter, Body, HTTPException, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse

from app.services.transcode_service import LiveHlsNotReady
from app.support.http import CHUNK_SIZE, http_error, ranged_file_response


def create_router(service: Any) -> APIRouter:
    router = APIRouter()

    @router.get("/api/transcode")
    async def transcode(request: Request, file: str = "") -> Response:
        source = await service.stat_indexed_video(file)
        if not source:
            raise HTTPException(
                status_code=404, detail={"error": "Video not found in index"}
            )
        try:
            output_path = await service.transcoding.ensure_playable_transcode(source)
        except Exception as error:
            raise http_error(
                500, "Transcode failed", error, service.root_dir, service.assets_root
            )
        return ranged_file_response(
            request,
            output_path,
            output_path.stat().st_size,
            "video/mp4",
            "public, max-age=86400",
            service.playback,
        )

    @router.post("/api/transcode/prepare")
    async def transcode_prepare(
        payload: Optional[Dict[str, Any]] = Body(default=None), file: str = ""
    ) -> Dict[str, Any]:
        payload = payload or {}
        source = await service.stat_indexed_video(
            file or str(payload.get("file") or "")
        )
        if not source:
            raise HTTPException(
                status_code=404, detail={"error": "Video not found in index"}
            )
        try:
            state = await service.transcoding.get_cache_state(source)
            if state["status"] != "ready" and not state["active"]:
                service.transcoding.start_playable_transcode(source)
            return {
                "status": "ready" if state["status"] == "ready" else "processing",
                "active": state["status"] != "ready",
                "size": state["size"],
                "seekable": state["status"] == "ready",
            }
        except Exception as error:
            raise http_error(
                500,
                "Failed to prepare transcode",
                error,
                service.root_dir,
                service.assets_root,
            )

    @router.get("/api/transcode/status")
    async def transcode_status(file: str = "") -> Dict[str, Any]:
        source = await service.stat_indexed_video(file)
        if not source:
            raise HTTPException(
                status_code=404, detail={"error": "Video not found in index"}
            )
        try:
            state = await service.transcoding.get_cache_state(source)
            return {
                "status": state["status"],
                "active": state["active"],
                "size": state["size"],
                "seekable": state["status"] == "ready",
            }
        except Exception as error:
            raise http_error(
                500,
                "Failed to get transcode status",
                error,
                service.root_dir,
                service.assets_root,
            )

    @router.get("/api/transcode-live")
    async def transcode_live(
        request: Request, file: str = "", decode: str = "software", start: float = 0
    ) -> Response:
        source = await service.stat_indexed_video(file)
        if not source:
            raise HTTPException(
                status_code=404, detail={"error": "Video not found in index"}
            )
        live_key, process = await service.transcoding.start_live_mp4(
            source, decode, start
        )

        async def body():
            try:
                while True:
                    if await request.is_disconnected():
                        break
                    chunk = await process.stdout.read(CHUNK_SIZE)  # type: ignore[union-attr]
                    if not chunk:
                        break
                    yield chunk
            finally:
                await service.transcoding.release_live_transcode(live_key, process)

        return StreamingResponse(
            body(),
            media_type="video/mp4",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )

    async def live_hls_playlist_response(
        file: str = "", decode: str = "software", start: float = 0
    ) -> Response:
        source = await service.stat_indexed_video(file)
        if not source:
            raise HTTPException(
                status_code=404, detail={"error": "Video not found in index"}
            )
        try:
            playlist_text = await service.transcoding.hls_playlist_text(
                source, decode, start
            )
        except FileNotFoundError:
            raise HTTPException(
                status_code=404, detail={"error": "Live HLS path not found"}
            )
        except LiveHlsNotReady as error:
            raise HTTPException(
                status_code=503,
                detail={
                    "error": "Live HLS transcode is not ready",
                    "details": str(error),
                },
            )
        return Response(
            playlist_text,
            media_type="application/x-mpegURL",
            headers={
                "Accept-Ranges": "bytes",
                "Cache-Control": "no-store, no-cache, must-revalidate",
                "Pragma": "no-cache",
                "X-Accel-Buffering": "no",
            },
        )

    @router.get("/api/transcode-live-hls/playlist.m3u8")
    async def transcode_live_hls_playlist(
        file: str = "", decode: str = "software", start: float = 0
    ) -> Response:
        return await live_hls_playlist_response(file, decode, start)

    @router.get("/api/transcode-live-hls")
    async def transcode_live_hls(
        file: str = "", decode: str = "software", start: float = 0
    ) -> Response:
        return await live_hls_playlist_response(file, decode, start)

    @router.get("/api/transcode-live-hls/segment/{hls_key}/{segment_name}")
    async def transcode_live_hls_segment(
        request: Request, hls_key: str, segment_name: str
    ) -> Response:
        segment_path = service.transcoding.resolve_hls_segment(hls_key, segment_name)
        if not segment_path:
            raise HTTPException(
                status_code=404, detail={"error": "Live HLS segment not found"}
            )
        return ranged_file_response(
            request,
            segment_path,
            segment_path.stat().st_size,
            "video/mp2t",
            "no-store, no-cache, must-revalidate",
            service.playback,
        )

    return router
