from pathlib import Path
from typing import Optional, Tuple

from fastapi import HTTPException, Request, Response
from fastapi.responses import StreamingResponse

from app.services.playback_service import PlaybackService
from app.models.ranges import (
    parse_range_header as parse_playback_range_header,
)
from app.models.errors import InvalidRangeError
from app.support.utils import redact_local_paths

CHUNK_SIZE = 512 * 1024


def parse_range_header(
    range_header: Optional[str], size: int
) -> Optional[Tuple[int, int]]:
    parsed = parse_playback_range_header(range_header, size)
    return None if parsed is None else (parsed.start, parsed.end)


def ranged_file_response(
    request: Request,
    path: Path,
    size: int,
    content_type: str,
    cache_control: str,
    playback: PlaybackService,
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
