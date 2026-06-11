import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

import uvicorn
from fastapi import Body, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import (
    FileResponse,
    JSONResponse,
    PlainTextResponse,
    StreamingResponse,
)
from fastapi.staticfiles import StaticFiles

from .container import ApplicationContainer
from .contexts.admin.domain.errors import AdminAuthenticationError, AdminValidationError
from .contexts.playback.application.use_cases import PlaybackUseCases
from .contexts.playback.domain.ranges import (
    parse_range_header as parse_playback_range_header,
)
from .contexts.transcoding.application.use_cases import LiveHlsNotReady
from .support.utils import create_bulk_job_status, parse_int, redact_local_paths
from .shared.errors import InvalidRangeError

CHUNK_SIZE = 512 * 1024


# Create the FastAPI app and wire routes to the media service.
def create_app(root_dir: Optional[Path] = None) -> FastAPI:
    service = ApplicationContainer(root_dir=root_dir)

    # Initialize and close service resources with the application lifespan.
    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        await service.init()
        try:
            yield
        finally:
            service.close()

    app = FastAPI(title="Local Media Player Service", lifespan=lifespan)
    app.state.media_service = service

    # Normalize FastAPI HTTPException payloads into the API error shape.
    @app.exception_handler(HTTPException)
    async def http_exception_handler(
        _request: Request, exc: HTTPException
    ) -> JSONResponse:
        if isinstance(exc.detail, dict) and "error" in exc.detail:
            return JSONResponse(
                exc.detail, status_code=exc.status_code, headers=exc.headers
            )
        return JSONResponse(
            {"error": str(exc.detail)}, status_code=exc.status_code, headers=exc.headers
        )

    @app.exception_handler(AdminAuthenticationError)
    async def admin_auth_exception_handler(
        _request: Request, exc: AdminAuthenticationError
    ) -> JSONResponse:
        return JSONResponse(
            {"error": str(exc) or "Administrator login required"},
            status_code=401,
            headers={"WWW-Authenticate": "Bearer"},
        )

    @app.exception_handler(AdminValidationError)
    async def admin_validation_exception_handler(
        _request: Request, exc: AdminValidationError
    ) -> JSONResponse:
        return JSONResponse(
            {"error": str(exc) or "Invalid administrator request"}, status_code=400
        )

    static_dir = service.root_dir / "static"

    # Return a lightweight connectivity response and diagnostic log entry.
    @app.get("/api/ping")
    async def ping(request: Request) -> PlainTextResponse:
        user_agent = request.headers.get("user-agent", "")
        line = f"[ping] {request.client.host if request.client else ''} {user_agent}\n"
        try:
            (service.root_dir / ".access-diagnostic.log").write_text(
                line, encoding="utf-8"
            )
        except OSError:
            pass
        return PlainTextResponse("pong")

    # Return the number of indexed videos.
    @app.get("/api/videos/count")
    async def videos_count() -> Dict[str, int]:
        return {"total": len(service.video_index)}

    # Return a paginated video listing with optional filters.
    @app.get("/api/videos")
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

    # Return tag counts for the current video index.
    @app.get("/api/tags")
    async def tags(limit: int = Query(180, ge=1, le=180)) -> Dict[str, Any]:
        try:
            return await service.get_tags(limit)
        except Exception as error:
            raise http_error(
                500, "Failed to get tags", error, service.root_dir, service.assets_root
            )

    # Rebuild the video index from the filesystem.
    @app.post("/api/videos/reindex")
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

    # Resolve a list of relative paths to indexed video records.
    @app.post("/api/videos/resolve")
    async def resolve_videos(
        payload: Optional[Dict[str, Any]] = Body(default=None),
    ) -> Dict[str, Any]:
        payload = payload or {}
        files = payload.get("files")
        return await service.resolve_videos(files if isinstance(files, list) else [])

    # Return recommendation records for the watch page.
    @app.post("/api/videos/recommend")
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

    # Return videos similar to the requested source file.
    @app.post("/api/videos/similar")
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

    # Stream an indexed source video with HTTP range support.
    @app.get("/api/stream")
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

    # Return or generate a thumbnail for an indexed source video.
    @app.get("/api/thumbnail")
    async def thumbnail(file: str = "") -> Response:
        source = await service.stat_indexed_video(file)
        if not source:
            raise HTTPException(
                status_code=404, detail={"error": "Video not found in index"}
            )
        try:
            path = await service.thumbnails.ensure_thumbnail(source)
            return FileResponse(
                path,
                media_type="image/jpeg",
                headers={"Cache-Control": "public, max-age=86400"},
            )
        except Exception as error:
            raise http_error(
                404,
                "Thumbnail unavailable",
                error,
                service.root_dir,
                service.assets_root,
            )

    # Return a cached playable MP4 transcode with HTTP range support.
    @app.get("/api/transcode")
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

    # Start or inspect a background playable transcode job.
    @app.post("/api/transcode/prepare")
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

    # Return cached transcode status for one source video.
    @app.get("/api/transcode/status")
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

    # Stream a live fragmented MP4 transcode for immediate playback.
    @app.get("/api/transcode-live")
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

        # Yield ffmpeg stdout until the stream ends or the client disconnects.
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

    # Start a live HLS transcode and return the playlist for Safari/iOS playback.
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

    # Return the live HLS playlist through an extension-bearing URL for native iOS players.
    @app.get("/api/transcode-live-hls/playlist.m3u8")
    async def transcode_live_hls_playlist(
        file: str = "", decode: str = "software", start: float = 0
    ) -> Response:
        return await live_hls_playlist_response(file, decode, start)

    # Preserve the previous HLS playlist endpoint.
    @app.get("/api/transcode-live-hls")
    async def transcode_live_hls(
        file: str = "", decode: str = "software", start: float = 0
    ) -> Response:
        return await live_hls_playlist_response(file, decode, start)

    # Return one generated live HLS segment by opaque stream key.
    @app.get("/api/transcode-live-hls/segment/{hls_key}/{segment_name}")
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

    # Return subtitle cache or generation status for one video.
    @app.get("/api/subtitles")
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

    # Start subtitle generation for one video.
    @app.post("/api/subtitles/prepare")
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

    # Return cached AI tags for one indexed video.
    @app.get("/api/videos/ai-tags")
    async def get_ai_tags(file: str = "") -> Dict[str, Any]:
        source = await service.stat_indexed_video(file)
        if not source:
            raise HTTPException(
                status_code=404, detail={"error": "Video not found in index"}
            )
        return service.ai_tag_state(source)

    # Start AI tag generation for one indexed video.
    @app.post("/api/videos/ai-tags")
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

    # Start AI tag cache generation for one indexed video or indexed directory prefix.
    @app.get("/api/cache/ai-tags")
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

    # Start subtitle cache generation for one indexed video or indexed directory prefix.
    @app.get("/api/cache/subtitles")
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

    # Start, inspect, or stop the all-video AI tag cache batch job.
    @app.get("/api/cache/ai-tags/all")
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

    # Start, inspect, or stop the all-video subtitle cache batch job.
    @app.get("/api/cache/subtitles/all")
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

    # Return service health and active job counts.
    @app.get("/api/health")
    async def health() -> Dict[str, Any]:
        subtitle_health = service.subtitles.health_summary()
        return {
            "ok": True,
            "framework": "fastapi",
            "count": len(service.video_index),
            "activeLiveTranscodes": len(service.active_live_transcodes),
            "activeSubtitleJobs": subtitle_health["activeJobs"],
            "activeAiTagJobs": len(service.ai_tag_jobs),
            "aiTags": {
                "enabled": True,
                "status": (
                    "ollama"
                    if service.app_config.ai_tags.model
                    and service.app_config.ollama.url
                    else "metadata"
                ),
            },
            "subtitles": {
                "generator": subtitle_health["generator"],
                "device": subtitle_health["device"],
                "targetLanguage": subtitle_health["targetLanguage"],
                "translationEnabled": subtitle_health["translationEnabled"],
            },
            "cacheJobs": service.cache_jobs,
            "cache": {
                "dir": str(service.cache_root),
            },
            "assets": {
                "dir": str(service.assets_root),
            },
            "index": service.index_status,
        }

    @app.post("/api/admin/login")
    async def admin_login(
        payload: Optional[Dict[str, Any]] = Body(default=None),
    ) -> Dict[str, Any]:
        payload = payload or {}
        return await service.admin.login(
            str(payload.get("username") or ""), str(payload.get("password") or "")
        )

    @app.post("/api/admin/logout")
    async def admin_logout(request: Request) -> Dict[str, bool]:
        return await service.admin.logout(bearer_token(request))

    @app.get("/api/admin/me")
    async def admin_me(request: Request) -> Dict[str, Any]:
        return await service.admin.me(bearer_token(request))

    @app.post("/api/admin/password")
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

    @app.get("/api/admin/videos")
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
        except (HTTPException, AdminAuthenticationError, AdminValidationError):
            raise
        except Exception as error:
            raise http_error(
                500,
                "Failed to get admin videos",
                error,
                service.root_dir,
                service.assets_root,
            )

    @app.post("/api/admin/videos/reindex")
    async def admin_reindex_videos(request: Request) -> Dict[str, Any]:
        try:
            return await service.admin.rebuild_index(bearer_token(request))
        except (HTTPException, AdminAuthenticationError, AdminValidationError):
            raise
        except Exception as error:
            raise http_error(
                500, "Failed to reindex", error, service.root_dir, service.assets_root
            )

    @app.post("/api/admin/videos/delete")
    async def admin_delete_videos(
        request: Request,
        payload: Optional[Dict[str, Any]] = Body(default=None),
    ) -> Dict[str, Any]:
        payload = payload or {}
        files = payload.get("files")
        relative_paths = files if isinstance(files, list) else [str(payload.get("file") or "")]
        try:
            return await service.admin.delete_videos(bearer_token(request), relative_paths)
        except FileNotFoundError:
            raise HTTPException(
                status_code=404, detail={"error": "Video not found in index"}
            )
        except (HTTPException, AdminAuthenticationError, AdminValidationError):
            raise
        except Exception as error:
            raise http_error(
                500,
                "Failed to move videos to trash",
                error,
                service.root_dir,
                service.assets_root,
            )

    @app.post("/api/admin/import/upload")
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
        except (HTTPException, AdminAuthenticationError, AdminValidationError):
            raise
        except Exception as error:
            raise http_error(
                500,
                "Failed to upload video",
                error,
                service.root_dir,
                service.assets_root,
            )

    @app.post("/api/admin/import/page/parse")
    async def admin_import_parse_page(
        request: Request,
        payload: Optional[Dict[str, Any]] = Body(default=None),
    ) -> Dict[str, Any]:
        payload = payload or {}
        try:
            return await service.admin.parse_import_page(
                bearer_token(request), str(payload.get("url") or "")
            )
        except (HTTPException, AdminAuthenticationError, AdminValidationError):
            raise
        except Exception as error:
            raise http_error(
                500,
                "Failed to parse page",
                error,
                service.root_dir,
                service.assets_root,
            )

    @app.post("/api/admin/import/url")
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
            )
        except (HTTPException, AdminAuthenticationError, AdminValidationError):
            raise
        except Exception as error:
            raise http_error(
                500,
                "Failed to submit URL import",
                error,
                service.root_dir,
                service.assets_root,
            )

    @app.post("/api/admin/import/magnet")
    async def admin_import_magnet(
        request: Request,
        payload: Optional[Dict[str, Any]] = Body(default=None),
    ) -> Dict[str, Any]:
        payload = payload or {}
        try:
            return await service.admin.submit_magnet_import(
                bearer_token(request),
                str(payload.get("magnet") or ""),
                str(payload.get("targetDir") or "imports"),
            )
        except (HTTPException, AdminAuthenticationError, AdminValidationError):
            raise
        except Exception as error:
            raise http_error(
                500,
                "Failed to submit magnet import",
                error,
                service.root_dir,
                service.assets_root,
            )

    @app.get("/api/admin/import/jobs")
    async def admin_import_jobs(request: Request) -> Dict[str, Any]:
        try:
            return await service.admin.list_import_jobs(bearer_token(request))
        except (HTTPException, AdminAuthenticationError, AdminValidationError):
            raise
        except Exception as error:
            raise http_error(
                500,
                "Failed to get import jobs",
                error,
                service.root_dir,
                service.assets_root,
            )

    @app.get("/api/admin/trash")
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
        except (HTTPException, AdminAuthenticationError, AdminValidationError):
            raise
        except Exception as error:
            raise http_error(
                500,
                "Failed to get trash",
                error,
                service.root_dir,
                service.assets_root,
            )

    @app.post("/api/admin/trash/restore")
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
        except (HTTPException, AdminAuthenticationError, AdminValidationError):
            raise
        except Exception as error:
            raise http_error(
                500,
                "Failed to restore trash items",
                error,
                service.root_dir,
                service.assets_root,
            )

    @app.post("/api/admin/trash/delete")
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
        except (HTTPException, AdminAuthenticationError, AdminValidationError):
            raise
        except Exception as error:
            raise http_error(
                500,
                "Failed to delete trash items",
                error,
                service.root_dir,
                service.assets_root,
            )

    @app.get("/api/admin/videos/status")
    async def admin_video_status(
        request: Request, file: str = "", lang: Optional[str] = None
    ) -> Dict[str, Any]:
        try:
            return await service.admin.video_status(bearer_token(request), file, lang)
        except FileNotFoundError:
            raise HTTPException(
                status_code=404, detail={"error": "Video not found in index"}
            )
        except (HTTPException, AdminAuthenticationError, AdminValidationError):
            raise
        except Exception as error:
            raise http_error(
                500,
                "Failed to get video status",
                error,
                service.root_dir,
                service.assets_root,
            )

    @app.get("/api/admin/videos/transcode/status")
    async def admin_transcode_status(
        request: Request, file: str = ""
    ) -> Dict[str, Any]:
        try:
            return await service.admin.transcode_status(bearer_token(request), file)
        except FileNotFoundError:
            raise HTTPException(
                status_code=404, detail={"error": "Video not found in index"}
            )
        except (HTTPException, AdminAuthenticationError, AdminValidationError):
            raise
        except Exception as error:
            raise http_error(
                500,
                "Failed to get transcode status",
                error,
                service.root_dir,
                service.assets_root,
            )

    @app.post("/api/admin/videos/transcode/prepare")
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
        except (HTTPException, AdminAuthenticationError, AdminValidationError):
            raise
        except Exception as error:
            raise http_error(
                500,
                "Failed to prepare transcode",
                error,
                service.root_dir,
                service.assets_root,
            )

    @app.get("/api/admin/videos/subtitles")
    async def admin_subtitle_state(
        request: Request, file: str = "", lang: Optional[str] = None
    ) -> Dict[str, Any]:
        try:
            return await service.admin.subtitle_state(bearer_token(request), file, lang)
        except FileNotFoundError:
            raise HTTPException(
                status_code=404, detail={"error": "Video not found in index"}
            )
        except (HTTPException, AdminAuthenticationError, AdminValidationError):
            raise
        except Exception as error:
            raise http_error(
                500,
                "Failed to get subtitles",
                error,
                service.root_dir,
                service.assets_root,
            )

    @app.post("/api/admin/videos/subtitles/prepare")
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
        except (HTTPException, AdminAuthenticationError, AdminValidationError):
            raise
        except Exception as error:
            raise http_error(
                500,
                "Failed to prepare subtitles",
                error,
                service.root_dir,
                service.assets_root,
            )

    @app.get("/api/admin/videos/ai-tags")
    async def admin_ai_tag_state(request: Request, file: str = "") -> Dict[str, Any]:
        try:
            return await service.admin.ai_tag_state(bearer_token(request), file)
        except FileNotFoundError:
            raise HTTPException(
                status_code=404, detail={"error": "Video not found in index"}
            )
        except (HTTPException, AdminAuthenticationError, AdminValidationError):
            raise
        except Exception as error:
            raise http_error(
                500,
                "Failed to get AI tags",
                error,
                service.root_dir,
                service.assets_root,
            )

    @app.post("/api/admin/videos/ai-tags")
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
        except (HTTPException, AdminAuthenticationError, AdminValidationError):
            raise
        except Exception as error:
            raise http_error(
                500,
                "Failed to prepare AI tags",
                error,
                service.root_dir,
                service.assets_root,
            )

    if static_dir.exists():
        # Serve the video listing page.
        @app.get("/", include_in_schema=False)
        async def index() -> FileResponse:
            return FileResponse(static_dir / "index.html")

        # Serve the administrator management page.
        @app.get("/admin", include_in_schema=False)
        async def admin_page() -> FileResponse:
            admin_html = static_dir / "admin" / "index.html"
            if not admin_html.exists():
                raise HTTPException(
                    status_code=404, detail={"error": "Admin page not found"}
                )
            return FileResponse(admin_html)

        # Serve the standalone video playback page.
        @app.get("/watch", include_in_schema=False)
        async def watch() -> FileResponse:
            return FileResponse(static_dir / "watch.html")

        app.mount("/", StaticFiles(directory=static_dir, html=True), name="static")

    return app


# Parse a single HTTP Range header into byte offsets.
def parse_range_header(
    range_header: Optional[str], size: int
) -> Optional[Tuple[int, int]]:
    parsed = parse_playback_range_header(range_header, size)
    return None if parsed is None else (parsed.start, parsed.end)


# Build a streaming file response with optional HTTP range support.
def ranged_file_response(
    request: Request,
    path: Path,
    size: int,
    content_type: str,
    cache_control: str,
    playback: PlaybackUseCases,
) -> Response:
    range_header = request.headers.get("range")
    if not range_header:
        return StreamingResponse(
            playback.iter_file(path, 0, size - 1, CHUNK_SIZE),
            media_type=content_type,
            headers={
                "Content-Length": str(size),
                "Accept-Ranges": "bytes",
                "Cache-Control": cache_control,
            },
        )

    try:
        parsed = playback.parse_range_header(range_header, size)
    except InvalidRangeError:
        return Response(
            status_code=416,
            headers={"Content-Range": f"bytes */{size}", "Accept-Ranges": "bytes"},
        )

    if parsed is None:
        start, end = 0, size - 1
    else:
        start, end = parsed.start, parsed.end

    return StreamingResponse(
        playback.iter_file(path, start, end, CHUNK_SIZE),
        status_code=206,
        media_type=content_type,
        headers={
            "Content-Range": f"bytes {start}-{end}/{size}",
            "Accept-Ranges": "bytes",
            "Content-Length": str(end - start + 1),
            "Cache-Control": cache_control,
        },
    )


# Build a sanitized HTTPException for user-facing API errors.
def http_error(
    status_code: int, message: str, error: Exception, *roots: Path
) -> HTTPException:
    return HTTPException(
        status_code=status_code,
        detail={
            "error": message,
            "details": redact_local_paths(str(error), roots),
        },
    )


def bearer_token(request: Request) -> str:
    authorization = request.headers.get("authorization", "").strip()
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() == "bearer" and token.strip():
        return token.strip()
    raise HTTPException(
        status_code=401,
        detail={"error": "Administrator login required"},
        headers={"WWW-Authenticate": "Bearer"},
    )


app = create_app()


# Run the ASGI server when invoked as a module entrypoint.
def main() -> None:
    service = app.state.media_service
    port = int(os.environ.get("PORT") or service.port)
    uvicorn.run("app.server:app", host="0.0.0.0", port=port, log_level="info")


if __name__ == "__main__":
    main()
