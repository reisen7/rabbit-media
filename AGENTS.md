# AGENTS.md - Development Guide for AI Coding Agents

## Project Overview
Local video library browser and playback service built with Python, FastAPI, and uvicorn. The service scans local directories for video files, serves a static Vue 3 + Bootstrap frontend, supports HTTP range streaming, ffmpeg thumbnails, ffmpeg transcoding, and embedded subtitle generation/translation adapted from `auto_ai_subtitle`.

Any subsequent development must follow the Architecture Constraints section in this file and use the domain-horizontal bounded context structure.

## Build, Run & Test Commands

### Environment
Use the conda `py39` environment for all Python commands:

```powershell
& D:\usr\anaconda3\shell\condabin\conda-hook.ps1
conda activate py39
```

### Dependencies
```powershell
python -m pip install -r requirements.txt
```

External requirements:
- ffmpeg and ffprobe must be installed and available in PATH.
- Subtitle generation uses `openai-whisper`, `torch`, and `translate` from `requirements.txt`.

### Running The Application
```powershell
python run.py
$env:PORT = "8080"; python run.py
```

The default port is read from `config.json` and falls back to 3000. Cache root is read from `cache.dir` in `config.json` and falls back to `.cache`. Video assets root is read from `assets.dir` or `assets.path` and falls back to the project root (`.`). Admin sqlite is read from `admin.database` and falls back to `.cache/admin.sqlite3`; first startup seeds `admin/admin` only when no admin user exists.

### Testing
```powershell
python -m pytest -q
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
```
project-root\
├── .cache\               # default generated cache root, configurable with cache.dir
├── app\
│   ├── server.py          # FastAPI app and HTTP routes
│   ├── container.py       # context wiring and application composition
│   ├── config\            # configuration classes and loaders
│   ├── shared\            # stable cross-context helpers
│   ├── support\           # cross-cutting technical helpers
│   ├── contexts\          # domain-horizontal bounded contexts
├── tests\
│   └── test_media_service.py
├── static\
│   ├── index.html         # static Vue list/search page
│   ├── watch.html         # static Vue playback detail page
│   ├── admin\             # static Vue administrator management page
│   ├── common.js          # shared Vue components/helpers
│   ├── app.js             # list page app
│   ├── watch.js           # playback page app
│   └── style.css          # Bootstrap supplements
├── THIRD_PARTY_NOTICES.md # bundled third-party source notices
├── run.py                 # Python entrypoint
├── requirements.txt
└── config.json
```

## Architecture Constraints

This project uses a domain-horizontal DDD structure: split by bounded context first, then layer inside each context. Do not return to a top-level technical split such as `app/domain`, `app/application`, and `app/infrastructure`.

### Context Layout

Required shape:

```text
app/
  server.py
  container.py
  config/
  shared/
  support/
  contexts/
    video_catalog/
      domain/
      application/
      infrastructure/
      presentation/
    playback/
      domain/
      application/
      infrastructure/
      presentation/
    thumbnails/
      domain/
      application/
      infrastructure/
      presentation/
    transcoding/
      domain/
      application/
      infrastructure/
      presentation/
    subtitles/
      domain/
      application/
      infrastructure/
      presentation/
    admin/
      domain/
      application/
      infrastructure/
      presentation/
```

The old top-level compatibility facades `app/media_service.py`, `app/transcoding.py`, and `app/subtitles.py` have been removed. Do not recreate them.

### Context Boundaries

| Context | Owns | Does not own |
| --- | --- | --- |
| `video_catalog` | Video scan, persisted index, search, pagination, recommendation, tags, metadata/probe cache, indexed relative path lookup | HTTP response objects, video byte streaming, thumbnail ffmpeg output, playable transcoding, subtitle generation |
| `playback` | Safe playback source use cases, byte range parsing, bounded file reads for streaming | Video scanning, ffmpeg, subtitle work, thumbnail cache |
| `thumbnails` | Thumbnail cache keys, thumbnail cache files, ffmpeg thumbnail generation, thumbnail concurrency | Video listing/search, streaming responses |
| `transcoding` | Cached playable MP4 transcodes, live MP4/HLS ffmpeg processes, transcode process limits, HLS segment path safety | Catalog search, subtitle content |
| `subtitles` | Subtitle language config, generation jobs, SRT parsing/loading, translation output, subtitle cache | Video index scans, HTTP responses, playback ranges |
| `admin` | Administrator authentication, sqlite-backed users/sessions, protected management use cases, admin video/cache orchestration | Public media playback, raw filesystem management, direct ffmpeg/subprocess work |
| `shared` | Stable cross-context errors, narrow path helpers, small immutable shared types | Business workflows, context-specific DTOs, miscellaneous utilities |
| `support` | Cross-cutting technical helpers such as JSON IO, subprocess wrappers, media type constants, timestamps, hashes, config helpers | Business workflows, context-specific orchestration |

### Layer Rules

Inside each context:

- `domain/` contains pure domain types and rules. It must not import FastAPI, HTTP classes, filesystem/pathlib, subprocess, ffmpeg, json, whisper, translate, or cache adapters.
- `application/` orchestrates use cases. It must not import FastAPI `Request`, `Response`, `StreamingResponse`, `FileResponse`, or `HTTPException`.
- `infrastructure/` owns technical details: `pathlib`, filesystem reads/writes, json cache files, subprocess, ffmpeg/ffprobe, whisper, translate, external tools, and local process management.
- `presentation/` is for context-local HTTP/presentation adapters if a context needs one. Keep global route registration in `app/server.py`.

### Cross-Context Dependencies

Allowed:

- `app/container.py` may instantiate infrastructure adapters and wire them into application use cases.
- A context may call another context through an application use case, facade, protocol/interface, or DTO passed in by the container.
- Legacy import compatibility must be handled by updating callers to the context/application/container path, not by recreating top-level facades.

Forbidden:

- One context directly importing another context's `domain/` or `infrastructure/` internals.
- Domain importing application, infrastructure, presentation, FastAPI, or local filesystem helpers.
- Application use cases accepting FastAPI `Request` or returning FastAPI response objects.
- Routes reaching into absolute local paths supplied by clients.

### New Feature Placement

| New feature | Put it in |
| --- | --- |
| New video list filter, sorting, tags, metadata, recommendation | `contexts/video_catalog/` |
| New direct playback/range behavior | `contexts/playback/` |
| New thumbnail size, format, cache policy, generation strategy | `contexts/thumbnails/` |
| New cached transcode format or live streaming mode | `contexts/transcoding/` |
| New subtitle language, translation provider, SRT/VTT parsing, subtitle cache state | `contexts/subtitles/` |
| Administrator login, sessions, password changes, protected management actions | `contexts/admin/` |
| Shared error class or narrow path helper used by multiple contexts | `shared/` |
| Cross-cutting technical helper used by multiple contexts | `support/` |
| Configuration dataclass or loader | `config/` |
| HTTP status mapping, query/body parsing, FastAPI response wrapping | `server.py` |
| Context wiring and adapter construction | `container.py` |

When uncertain, choose the bounded context named by the user-visible capability, not the technology used to implement it.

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

- ffmpeg/ffprobe work belongs in infrastructure.
- Expensive work must remain isolated with subprocesses, executors, semaphores, locks, or bounded active process registries.
- Live ffmpeg processes must be cleaned up when clients disconnect or when process limits evict old work.
- HLS segment access must use opaque keys and safe cache directory resolution.

Subtitles:

- Whisper, translate, SRT cache files, generated audio, and job directories belong in subtitles infrastructure.
- Routes may start or inspect jobs only through subtitles application use cases.
- Generated subtitle state must preserve current frontend payload fields.

Thumbnails:

- Thumbnail cache keys and ffmpeg generation belong in thumbnails infrastructure.
- Catalog may identify the source video, but thumbnail generation must stay in the thumbnails context.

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

Use the conda `py39` environment:

```powershell
& D:\usr\anaconda3\shell\condabin\conda-hook.ps1
conda activate py39
python -m pytest -q
```

### Code Review Checklist

- Is the change placed in the correct bounded context?
- Did `server.py` stay limited to HTTP parsing, response wrapping, status codes, and error conversion?
- Did application code avoid FastAPI request/response classes?
- Did domain code remain pure?
- Are absolute paths hidden from clients?
- Are file parameters resolved through indexed relative paths?
- Are expensive ffmpeg/ffprobe/subtitle operations bounded and cancellable where needed?
- Are old top-level facades still absent?
- Are tests added or updated for changed behavior?

### Anti-Patterns

- Reintroducing top-level technical layers such as `app/domain`, `app/application`, or `app/infrastructure`.
- Turning `shared/` into a miscellaneous dumping ground.
- Leaving loose helper modules directly under `app/`.
- A context directly importing another context's `infrastructure/`.
- Domain importing FastAPI, HTTP objects, `pathlib`, json, ffmpeg, subprocess, whisper, or translate.
- Application use cases directly spawning subprocesses.
- Routes accessing absolute paths or trusting client paths.
- Infrastructure returning FastAPI `Response` objects.
- Recreating `app/media_service.py`, `app/transcoding.py`, or `app/subtitles.py`.

## Code Style Guidelines

### Backend
- Python 3.9.
- FastAPI route handlers should stay in `app/server.py`.
- Service logic should live in the domain-horizontal contexts under `app/contexts/`; do not recreate old top-level facades such as `app/media_service.py`, `app/transcoding.py`, or `app/subtitles.py`.
- Prefer async route handlers and use executors/subprocesses for blocking ffmpeg work.
- Use type hints for public functions and service methods when practical.
- Return JSON errors in the shape `{ "error": "message", "details": "..." }` where possible.

### Frontend
- Existing frontend is static Vue 3 and Bootstrap 5 under `static\`, loaded by CDN with no build step.
- Keep the list page (`index.html` + `app.js`) separate from the playback page (`watch.html` + `watch.js`).
- Put shared helpers and reusable Vue components in `static\common.js`.
- Keep API calls relative, e.g. `/api/videos`.
- Prefer Bootstrap components/utilities before adding hand-written CSS.

### Security
- Never expose absolute local paths to clients.
- All file access must resolve through indexed relative paths and safe root checks.
- Reject path traversal attempts and unknown files with 404-style API responses.

### HTTP Streaming
- Support `Range` headers for video endpoints.
- Return 206 Partial Content for valid ranges.
- Return 416 Range Not Satisfiable for invalid ranges.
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
