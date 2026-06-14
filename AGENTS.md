# AGENTS.md - Development Guide for AI Coding Agents

## Project Overview
Local video library browser and playback service built with Python, FastAPI, and uvicorn. The service scans local directories for video files, serves a static Vue 3 + Bootstrap frontend, supports HTTP range streaming, ffmpeg thumbnails, ffmpeg transcoding, and embedded subtitle generation/translation adapted from `auto_ai_subtitle`.

Any subsequent development must follow the Architecture Constraints section in this file and use the classic three-layer structure.

## Build, Run & Test Commands

### Environment
Use uv for all Python commands:

```powershell
uv run python --version
```

### Dependencies
```powershell
uv sync
```

External requirements:
- ffmpeg and ffprobe must be installed and available in PATH.
- Subtitle generation uses `openai-whisper`, `torch`, and `translate` from `pyproject.toml`.

### Running The Application
```powershell
uv run python run.py
$env:PORT = "8080"; uv run python run.py
```

The default port is read from `config.json` and falls back to 3000. Cache root is read from `cache.dir` in `config.json` and falls back to `.cache`. Video assets root is read from `assets.dir` or `assets.path` and falls back to the project root (`.`). Admin sqlite is read from `admin.database` and falls back to `.cache/admin.sqlite3`; first startup seeds `admin/admin` only when no admin user exists.

### Testing
```powershell
uv run python -m pytest -q
```

Manual smoke checks:
- Navigate to `http://localhost:3000`
- Video detail page: open `/watch?file=<relative-path>`
- Admin page: open `/admin`
- Health: GET `/api/health`
- Video list: GET `/api/videos`
- Streaming: GET `/api/stream?file=<relative-path>`
- Transcoding: GET `/api/transcode?file=<relative-path>`
- Subtitles: GET `/api/subtitles?file=<relative-path>&lang=auto`

## Project Structure
```text
project-root/
├── .cache/                  # default generated cache root, configurable with cache.dir
├── app/
│   ├── server.py             # FastAPI app creation, lifespan, exception handlers, router registration
│   ├── container.py          # dependency wiring and application composition
│   ├── config/               # configuration classes and loaders
│   ├── routers/              # HTTP API layer
│   ├── services/             # business/service layer
│   │   └── tagging/          # video tag business rules
│   ├── repositories/         # sqlite/json/filesystem-backed data access
│   ├── infrastructure/       # ffmpeg, whisper, DLNA, downloaders, external tool adapters
│   ├── models/               # DTOs, simple data models, application errors
│   └── support/              # narrow cross-cutting technical helpers
├── tests/
│   └── test_media_service.py
├── static/
│   ├── index.html
│   ├── watch.html
│   ├── admin/
│   ├── common.js
│   ├── app.js
│   ├── watch.js
│   └── style.css
├── THIRD_PARTY_NOTICES.md
├── run.py
├── pyproject.toml
├── uv.lock
└── config.json
```

## Architecture Constraints

This project uses a classic three-layer architecture, with a small infrastructure adapter layer for external tools.

### Layer Responsibilities

| Layer | Owns | Must not own |
| --- | --- | --- |
| `routers/` | FastAPI routes, query/body/header parsing, HTTP response classes, status code mapping, auth token extraction | Business rules, raw filesystem access, sqlite queries, ffmpeg/whisper/subprocess work |
| `services/` | Business workflows, orchestration, validation, pagination/search/recommendation, cache job coordination, admin use cases | FastAPI `Request`/`Response`/`HTTPException`, route decorators, direct HTTP concerns |
| `repositories/` | Persistent data access: sqlite, JSON index/cache files, trash index files, repository-style filesystem reads/writes | HTTP classes, request parsing, user-facing response shaping |
| `infrastructure/` | External technical adapters: ffmpeg/ffprobe, live transcode process management, whisper/translation, DLNA casting, URL/magnet import tools | HTTP routes, application-level payload shaping |
| `models/` | Small DTOs, dataclasses, stable application errors | IO, subprocesses, framework-specific objects |
| `support/` | Narrow cross-cutting helpers such as media constants, JSON helpers, path helpers, HTTP response helpers | Business workflows or large mixed utility modules |

### Dependency Rules

Allowed dependency direction:

```text
routers -> services -> repositories
                  \-> infrastructure
services/repositories/infrastructure -> models/support
server/container -> all layers for wiring only
```

Rules:
- `routers/` may import FastAPI and may call services.
- `services/` must not import FastAPI request/response classes or route decorators.
- `repositories/` and `infrastructure/` must not return FastAPI response objects.
- `models/` must remain lightweight and free of filesystem, subprocess, ffmpeg, whisper, translate, sqlite, and FastAPI dependencies.
- `container.py` is the composition root and wires repositories/infrastructure into services.
- Do not recreate old top-level facades such as `app/media_service.py`, `app/transcoding.py`, or `app/subtitles.py`.
- Do not reintroduce the old DDD `app/contexts/` layout.

### New Feature Placement

| New feature | Put it in |
| --- | --- |
| New API route or HTTP response behavior | `routers/` |
| Video list filter, sorting, tags, metadata, recommendation | `services/` plus repository/infrastructure support as needed |
| Direct playback/range behavior | `services/playback_service.py` and `support/http.py` for HTTP wrapping |
| Thumbnail size, format, cache policy, generation strategy | `services/thumbnail_service.py` and `infrastructure/thumbnail_service.py` |
| Cached transcode format or live streaming mode | `services/transcode_service.py` and `infrastructure/` |
| Subtitle language, translation provider, SRT/VTT parsing, subtitle cache state | `services/subtitles_service.py` and `infrastructure/subtitle_service.py` |
| Administrator login, sessions, password changes, protected management actions | `services/admin_service.py` and `repositories/admin_repository.py` |
| Admin import/download/trash storage details | `infrastructure/video_import_service.py` or `repositories/trash_repository.py` |
| SQLite or JSON persistence | `repositories/` |
| ffmpeg/ffprobe/whisper/translate/DLNA/subprocess adapters | `infrastructure/` |
| Shared DTO or error type | `models/` |
| Configuration dataclass or loader | `config/` |
| Cross-cutting helper used by multiple layers | `support/` |

When uncertain, place HTTP concerns in `routers/`, orchestration in `services/`, persistence in `repositories/`, and external tool/process code in `infrastructure/`.

### API Compatibility

These routes must remain compatible unless a migration plan explicitly changes them:

- `GET /api/health`
- `GET /api/videos`
- `GET /api/stream`
- `GET /api/transcode`
- `GET /api/subtitles`
- `GET /watch?file=<relative-path>`

Keep frontend calls relative, keep payload field names stable, and never expose absolute local paths to clients. API errors should use `{ "error": "message", "details": "..." }` where practical.

### File Path Safety

- Client `file` parameters are never trusted as filesystem paths.
- Resolve files through the indexed `relativePath` lookup first.
- Reject unknown files and traversal attempts with 404-style API responses.
- Safe path checks must ensure resolved paths stay under the configured root.
- Cache directories are excluded from scans, including configured `cache.dir`.
- Video scans start from configured `assets.dir` or `assets.path`; relative configured paths resolve from the project root.
- Do not send absolute local paths in JSON payloads or error details.

### Streaming And Media Constraints

Playback:
- Support HTTP `Range` headers.
- Valid ranges return `206 Partial Content`.
- Invalid ranges return `416 Range Not Satisfiable`.
- All stream responses, including 416, include `Accept-Ranges: bytes`.

Transcoding:
- ffmpeg/ffprobe work belongs in `infrastructure/`.
- Expensive work must remain isolated with subprocesses, executors, semaphores, locks, or bounded active process registries.
- Live ffmpeg processes must be cleaned up when clients disconnect or when process limits evict old work.
- HLS segment access must use opaque keys and safe cache directory resolution.

Subtitles:
- Whisper, translate, SRT cache files, generated audio, and job directories belong in `infrastructure/`.
- Routes may start or inspect jobs only through services.
- Generated subtitle state must preserve current frontend payload fields.

Thumbnails:
- Thumbnail cache keys and ffmpeg generation belong in `infrastructure/`.
- Video services may identify the source video, but thumbnail generation must stay out of routers.

### Tests

Backend behavior changes should add or update tests for:

- `/api/health`
- `/api/videos`
- unknown indexed file requests
- path traversal attempts
- `Range` 206 and 416 behavior
- `/api/subtitles`
- configured `cache.dir`
- cache and process status payloads when changed

Use uv:

```powershell
uv run python -m pytest -q
```

### Code Review Checklist

- Is the change in the correct layer?
- Are routes limited to HTTP parsing, response wrapping, status codes, and error conversion?
- Did service code avoid FastAPI request/response classes?
- Are persistence details isolated in `repositories/` where practical?
- Are ffmpeg/ffprobe/subtitle/download processes isolated in `infrastructure/`?
- Are absolute paths hidden from clients?
- Are file parameters resolved through indexed relative paths?
- Are expensive media operations bounded and cancellable where needed?
- Are old `app/contexts/` modules still absent?
- Are tests added or updated for changed behavior?

### Anti-Patterns

- Reintroducing `app/contexts/`.
- Turning `support/` into a miscellaneous dumping ground.
- Leaving loose helper modules directly under `app/`.
- Importing FastAPI request/response classes in services or repositories.
- Routes accessing absolute paths or trusting client paths.
- Infrastructure or repositories returning FastAPI `Response` objects.
- Recreating `app/media_service.py`, `app/transcoding.py`, or `app/subtitles.py`.

## Code Style Guidelines

### Backend
- Python 3.9.
- FastAPI route handlers live in `app/routers/`.
- Service logic lives in `app/services/`.
- Persistence details live in `app/repositories/`.
- External process/tool adapters live in `app/infrastructure/`.
- Prefer async route handlers and use executors/subprocesses for blocking media work.
- Use type hints for public functions and service methods when practical.
- Return JSON errors in the shape `{ "error": "message", "details": "..." }` where possible.

### Frontend
- Existing frontend is static Vue 3 and Bootstrap 5 under `static/`, loaded by CDN with no build step.
- Keep the list page (`index.html` + `app.js`) separate from the playback page (`watch.html` + `watch.js`).
- Put shared helpers and reusable Vue components in `static/common.js`.
- Keep API calls relative, e.g. `/api/videos`.
- Prefer Bootstrap components/utilities before adding hand-written CSS.

### Security
- Never expose absolute local paths to clients.
- All file access must resolve through indexed relative paths and safe root checks.
- Reject path traversal attempts and unknown files with 404-style API responses.

### HTTP Streaming
- Support `Range` headers for video endpoints.
- Return `206 Partial Content` for valid ranges.
- Return `416 Range Not Satisfiable` for invalid ranges.
- Include `Accept-Ranges: bytes`.

### Process Management
- Use subprocess execution for ffmpeg/ffprobe and blocking media work.
- Clean up live ffmpeg processes on request close.
- Limit concurrent expensive work with semaphores or bounded executors.
- After smoke tests that start a server process, stop the process and verify the port is closed.

## Modification Guidelines
- Keep changes focused and compatible with the existing frontend API contract.
- Add or update tests for backend behavior changes.
- Preserve cache directories unless the user asks to reset caches.
- Do not reintroduce the old Node/Express backend.
