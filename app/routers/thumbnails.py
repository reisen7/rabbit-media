from typing import Any

from fastapi import APIRouter, HTTPException, Response
from fastapi.responses import FileResponse

from app.support.http import http_error


def create_router(service: Any) -> APIRouter:
    router = APIRouter()

    @router.get("/api/thumbnail")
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

    return router
