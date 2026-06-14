import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Dict, Optional

import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from .container import ApplicationContainer
from .models.admin_errors import AdminAuthenticationError, AdminValidationError
from .routers.admin import create_router as create_admin_router
from .routers.playback import create_router as create_playback_router
from .routers.subtitles import create_router as create_subtitles_router
from .routers.thumbnails import create_router as create_thumbnails_router
from .routers.transcoding import create_router as create_transcoding_router
from .routers.videos import create_router as create_video_catalog_router
from .support.http import (
    bearer_token,
    http_error,
    parse_range_header,
    ranged_file_response,
)


def create_app(root_dir: Optional[Path] = None) -> FastAPI:
    service = ApplicationContainer(root_dir=root_dir)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        await service.init()
        try:
            yield
        finally:
            service.close()

    app = FastAPI(title="Local Media Player Service", lifespan=lifespan)
    app.state.media_service = service
    register_exception_handlers(app)
    register_context_routes(app, service)
    register_service_routes(app, service)
    register_static_routes(app, service.root_dir / "static")
    return app


def register_exception_handlers(app: FastAPI) -> None:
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


def register_context_routes(app: FastAPI, service: ApplicationContainer) -> None:
    app.include_router(create_video_catalog_router(service))
    app.include_router(create_playback_router(service))
    app.include_router(create_thumbnails_router(service))
    app.include_router(create_transcoding_router(service))
    app.include_router(create_subtitles_router(service))
    app.include_router(create_admin_router(service))


def register_service_routes(app: FastAPI, service: ApplicationContainer) -> None:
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


def register_static_routes(app: FastAPI, static_dir: Path) -> None:
    if not static_dir.exists():
        return

    @app.get("/", include_in_schema=False)
    async def index() -> FileResponse:
        return FileResponse(static_dir / "index.html")

    @app.get("/admin", include_in_schema=False)
    async def admin_page() -> FileResponse:
        admin_html = static_dir / "admin" / "index.html"
        if not admin_html.exists():
            raise HTTPException(
                status_code=404, detail={"error": "Admin page not found"}
            )
        return FileResponse(admin_html)

    @app.get("/watch", include_in_schema=False)
    async def watch() -> FileResponse:
        return FileResponse(static_dir / "watch.html")

    app.mount("/", StaticFiles(directory=static_dir, html=True), name="static")


app = create_app()


def main() -> None:
    service = app.state.media_service
    port = int(os.environ.get("PORT") or service.port)
    uvicorn.run("app.server:app", host="0.0.0.0", port=port, log_level="info")


if __name__ == "__main__":
    main()
