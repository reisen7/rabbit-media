import asyncio
import sqlite3
import shutil
from pathlib import Path
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient

from app.container import ApplicationContainer
from app.server import create_app
from app.contexts.subtitles.infrastructure.subtitle_service import (
    SubtitleService,
    parse_srt_cues,
    resolve_subtitle_device,
    resolve_subtitle_languages,
)
from app.contexts.transcoding.infrastructure.ffmpeg_transcode_service import build_h264_hls_args, build_h264_pipe_args
from app.contexts.video_catalog.application.tagging import build_video_tags, resolve_tag_keywords
from app.config import resolve_assets_root
from app.config import resolve_admin_database_path
from app.support.utils import resolve_cache_root
from tools.migrate_cache_paths import migrate_legacy_cache_paths


def write_static_files(root: Path) -> None:
    static = root / "static"
    static.mkdir()
    admin_static = static / "admin"
    admin_static.mkdir()
    (static / "index.html").write_text("<!doctype html><title>test</title>", encoding="utf-8")
    (admin_static / "index.html").write_text("<!doctype html><title>admin</title>", encoding="utf-8")
    (static / "app.js").write_text("console.log('test');", encoding="utf-8")
    (static / "style.css").write_text("body{}", encoding="utf-8")


def write_sample_video(root: Path) -> Path:
    video_dir = root / "assets"
    video_dir.mkdir()
    sample = video_dir / "sample.mp4"
    if shutil.which("ffmpeg"):
        result = __import__("subprocess").run(
            [
                "ffmpeg",
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-i",
                "testsrc=size=64x64:rate=1",
                "-t",
                "1",
                "-pix_fmt",
                "yuv420p",
                str(sample),
            ],
            check=False,
        )
        if result.returncode == 0:
            return sample
    sample.write_bytes(b"\x00" * 4096)
    return sample


@pytest.fixture()
def sample_root(tmp_path: Path) -> Path:
    write_static_files(tmp_path)
    write_sample_video(tmp_path)
    (tmp_path / "config.json").write_text(
        '{"server":{"maxConcurrentProbes":1,"maxConcurrentThumbnails":1},"subtitles":{"translateThreads":1,"languages":["auto","en"]}}',
        encoding="utf-8",
    )
    return tmp_path


async def make_client(root: Path):
    app = create_app(root_dir=root)
    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            yield client


@pytest.mark.asyncio
async def test_health_and_video_listing(sample_root: Path) -> None:
    async for client in make_client(sample_root):
        health = await client.get("/api/health")
        assert health.status_code == 200
        assert health.json()["framework"] == "fastapi"
        assert health.json()["count"] == 1

        index = await client.get("/")
        assert index.status_code == 200
        assert "<title>test</title>" in index.text

        videos = await client.get("/api/videos?limit=5")
        assert videos.status_code == 200
        data = videos.json()
        assert data["total"] == 1
        assert data["videos"][0]["relativePath"] == "assets/sample.mp4"
        assert data["videos"][0]["thumbnailUrl"].startswith("/api/thumbnail")


@pytest.mark.asyncio
async def test_health_reports_configured_cache_dir(tmp_path: Path) -> None:
    write_static_files(tmp_path)
    write_sample_video(tmp_path)
    (tmp_path / "config.json").write_text('{"cache":{"dir":"runtime-cache"}}', encoding="utf-8")

    async for client in make_client(tmp_path):
        health = await client.get("/api/health")

        assert health.status_code == 200
        assert health.json()["cache"]["dir"].endswith("runtime-cache")


@pytest.mark.asyncio
async def test_assets_dir_config_controls_video_scan_root(tmp_path: Path) -> None:
    write_static_files(tmp_path)
    library = tmp_path / "library"
    library.mkdir()
    write_sample_video(library)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "outside.mp4").write_bytes(b"outside")
    (tmp_path / "config.json").write_text('{"assets":{"dir":"library"}}', encoding="utf-8")

    async for client in make_client(tmp_path):
        health = await client.get("/api/health")
        videos = await client.get("/api/videos?limit=5")

        assert health.status_code == 200
        assert health.json()["assets"]["dir"].endswith("library")
        assert videos.status_code == 200
        assert videos.json()["total"] == 1
        assert videos.json()["videos"][0]["relativePath"] == "assets/sample.mp4"


@pytest.mark.asyncio
async def test_range_stream_and_path_traversal(sample_root: Path) -> None:
    async for client in make_client(sample_root):
        response = await client.get("/api/stream?file=assets/sample.mp4", headers={"Range": "bytes=0-9"})
        assert response.status_code == 206
        assert response.headers["content-range"].startswith("bytes 0-9/")
        assert response.headers["accept-ranges"] == "bytes"
        assert len(response.content) == 10

        unknown = await client.get("/api/stream?file=assets/missing.mp4")
        assert unknown.status_code == 404
        assert unknown.json()["error"] == "Video not found in index"

        invalid = await client.get("/api/stream?file=../config.json")
        assert invalid.status_code == 404
        assert invalid.json()["error"] == "Video not found in index"

        unsatisfiable = await client.get(
            "/api/stream?file=assets/sample.mp4",
            headers={"Range": "bytes=999999-1000000"},
        )
        assert unsatisfiable.status_code == 416
        assert unsatisfiable.headers["accept-ranges"] == "bytes"


@pytest.mark.asyncio
async def test_resolve_recommend_and_tags(sample_root: Path) -> None:
    async for client in make_client(sample_root):
        resolved = await client.post("/api/videos/resolve", json={"files": ["assets/sample.mp4", "missing.mp4"]})
        assert resolved.status_code == 200
        assert len(resolved.json()["videos"]) == 1

        recommended = await client.post("/api/videos/recommend", json={"watched": [], "limit": 3})
        assert recommended.status_code == 200
        assert len(recommended.json()["videos"]) == 1

        tags = await client.get("/api/tags")
        assert tags.status_code == 200
        assert any(tag["name"] == "MP4" for tag in tags.json()["tags"])


@pytest.mark.asyncio
async def test_admin_auth_and_video_management(sample_root: Path) -> None:
    async for client in make_client(sample_root):
        admin_page = await client.get("/admin")
        assert admin_page.status_code == 200
        assert "<title>admin</title>" in admin_page.text

        protected = await client.get("/api/admin/videos")
        assert protected.status_code == 401

        bad_login = await client.post("/api/admin/login", json={"username": "admin", "password": "bad"})
        assert bad_login.status_code == 401

        login = await client.post("/api/admin/login", json={"username": "admin", "password": "admin"})
        assert login.status_code == 200
        token = login.json()["token"]
        headers = {"Authorization": f"Bearer {token}"}

        me = await client.get("/api/admin/me", headers=headers)
        assert me.status_code == 200
        assert me.json()["user"]["username"] == "admin"

        videos = await client.get("/api/admin/videos?limit=5", headers=headers)
        assert videos.status_code == 200
        assert videos.json()["total"] == 1
        assert videos.json()["videos"][0]["relativePath"] == "assets/sample.mp4"
        assert str(sample_root) not in videos.text

        status = await client.get("/api/admin/videos/status?file=assets/sample.mp4", headers=headers)
        assert status.status_code == 200
        assert status.json()["relativePath"] == "assets/sample.mp4"
        assert "transcode" in status.json()
        assert "subtitles" in status.json()
        assert "aiTags" in status.json()

        traversal = await client.get("/api/admin/videos/status?file=../config.json", headers=headers)
        assert traversal.status_code == 404

        reindex = await client.post("/api/admin/videos/reindex", headers=headers)
        assert reindex.status_code == 200
        assert reindex.json()["total"] == 1

        logout = await client.post("/api/admin/logout", headers=headers)
        assert logout.status_code == 200
        after_logout = await client.get("/api/admin/me", headers=headers)
        assert after_logout.status_code == 401


@pytest.mark.asyncio
async def test_admin_password_is_hashed_in_sqlite_and_can_be_changed(sample_root: Path) -> None:
    async for client in make_client(sample_root):
        database = sample_root / ".cache" / "admin.sqlite3"
        assert database.exists()
        with sqlite3.connect(database) as connection:
            row = connection.execute("SELECT username, password_hash FROM admin_users").fetchone()

        assert row[0] == "admin"
        assert row[1] != "admin"
        assert row[1].startswith("pbkdf2_sha256$")

        login = await client.post("/api/admin/login", json={"username": "admin", "password": "admin"})
        token = login.json()["token"]
        headers = {"Authorization": f"Bearer {token}"}

        changed = await client.post(
            "/api/admin/password",
            headers=headers,
            json={"currentPassword": "admin", "newPassword": "newpass"},
        )
        assert changed.status_code == 200

        old_login = await client.post("/api/admin/login", json={"username": "admin", "password": "admin"})
        assert old_login.status_code == 401

        new_login = await client.post("/api/admin/login", json={"username": "admin", "password": "newpass"})
        assert new_login.status_code == 200


@pytest.mark.asyncio
async def test_embedded_subtitle_generator_contract(sample_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_generator(**kwargs: Any) -> None:
        kwargs["raw_srt_path"].write_text("1\n00:00:00,000 --> 00:00:00,500\nraw\n\n", encoding="utf-8")
        kwargs["translated_srt_path"].write_text(
            "1\n00:00:00,000 --> 00:00:00,500\ntranslated\n\n",
            encoding="utf-8",
        )
        kwargs["progress"]("success")

    monkeypatch.setattr("app.contexts.subtitles.infrastructure.subtitle_service.run_auto_ai_subtitle_job", fake_generator)

    async for client in make_client(sample_root):
        prepare = await client.post("/api/subtitles/prepare?file=assets/sample.mp4&lang=en")
        assert prepare.status_code in {200, 202}

        for _ in range(20):
            state = await client.get("/api/subtitles?file=assets/sample.mp4&lang=en")
            if state.json()["status"] == "ready":
                break
            await asyncio.sleep(0.05)

        data = state.json()
        assert data["status"] == "ready"
        assert data["source"] == "embedded_auto_ai_subtitle"
        assert data["translated"] is True
        assert data["cues"][0]["text"] == "translated"


async def wait_for_cache_job(client: AsyncClient, url: str) -> dict:
    for _ in range(40):
        response = await client.get(url)
        assert response.status_code == 200
        data = response.json()
        if not data["running"]:
            return data
        await asyncio.sleep(0.2)
    raise AssertionError("cache job did not finish")


@pytest.mark.asyncio
async def test_ai_tag_cache_endpoints_support_prefix_and_status(sample_root: Path) -> None:
    async for client in make_client(sample_root):
        start = await client.get("/api/cache/ai-tags?file=assets")

        assert start.status_code == 202
        assert start.json()["cache"] == "ai-tags"
        assert start.json()["total"] == 1

        status = await wait_for_cache_job(client, "/api/cache/ai-tags/all?status=1")
        assert status["status"] == "completed"
        assert status["ready"] == 1

        cached = await client.get("/api/videos/ai-tags?file=assets/sample.mp4")
        assert cached.status_code == 200
        assert cached.json()["status"] == "ready"
        assert "MP4" in cached.json()["tags"]


@pytest.mark.asyncio
async def test_subtitle_cache_endpoints_support_prefix_status_and_exact_file(
    sample_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_generator(**kwargs: Any) -> None:
        kwargs["raw_srt_path"].write_text("1\n00:00:00,000 --> 00:00:00,500\nraw\n\n", encoding="utf-8")
        kwargs["translated_srt_path"].write_text(
            "1\n00:00:00,000 --> 00:00:00,500\ntranslated\n\n",
            encoding="utf-8",
        )
        kwargs["progress"]("success")

    monkeypatch.setattr("app.contexts.subtitles.infrastructure.subtitle_service.run_auto_ai_subtitle_job", fake_generator)

    async for client in make_client(sample_root):
        start = await client.get("/api/cache/subtitles?file=assets&lang=en")

        assert start.status_code == 202
        assert start.json()["cache"] == "subtitles"
        assert start.json()["language"] == "en"

        status = await wait_for_cache_job(client, "/api/cache/subtitles/all?status=1")
        assert status["status"] == "completed"
        assert status["ready"] == 1

        exact = await client.get("/api/cache/subtitles?file=assets/sample.mp4&lang=en")
        assert exact.status_code == 200
        assert exact.json()["status"] == "ready"
        assert exact.json()["cache"] == "subtitles"
        assert exact.json()["cueCount"] == 1


def test_srt_parser() -> None:
    cues = parse_srt_cues("1\n00:00:01,000 --> 00:00:02,500\nhello\n\n")
    assert cues == [{"id": "1-1.000-2.500", "start": 1.0, "end": 2.5, "text": "hello"}]


def test_subtitle_device_uses_whisper_config() -> None:
    assert resolve_subtitle_device({"whisper": {"gpu": True, "device": 0}}) == "cuda:0"
    assert resolve_subtitle_device({"whisper": {"gpu": False, "device": 0}}) == "cpu"
    assert resolve_subtitle_device({"subtitles": {"device": "cpu"}, "whisper": {"gpu": True}}) == "cpu"


def test_tag_keywords_use_config() -> None:
    assert resolve_tag_keywords({}) == []

    tag_keywords = resolve_tag_keywords(
        {
            "tags": {
                "keywords": [
                    {"tag": "自定义", "keywords": ["needle"]},
                    {"tag": "单词默认"},
                ]
            }
        }
    )
    item = {
        "relativePath": "assets/needle/sample.mp4",
        "name": "sample.mp4",
        "extension": ".mp4",
        "size": 1024,
    }

    tags = build_video_tags(item, {}, tag_keywords)

    assert "自定义" in tags
    assert "合集" not in tags


def test_subtitle_languages_use_config() -> None:
    assert resolve_subtitle_languages({}) == {"auto"}
    assert resolve_subtitle_languages({"subtitles": {"languages": ["ja", "zh-Hans"]}}) == {
        "auto",
        "ja",
        "zh-Hans",
    }


def test_subtitle_target_language_uses_flat_config(tmp_path: Path) -> None:
    service = SubtitleService(tmp_path, {"subtitles": {"targetLanguage": "ja"}}, tmp_path / "subtitles")
    assert service.target_language == "ja"


def test_live_hls_args_use_hls_output() -> None:
    args = build_h264_hls_args(
        Path("input.mkv"),
        Path("index.m3u8"),
        Path("segment-%05d.ts"),
        "/api/transcode-live-hls/segment/key/",
        start_time=12.5,
    )

    assert "hls" in args
    assert "mp4" not in args
    assert args[args.index("-ss") + 1] == "12.500"
    assert "-hls_segment_filename" in args
    assert "/api/transcode-live-hls/segment/key/" in args
    assert args[-1] == "index.m3u8"


def test_live_pipe_args_support_start_time() -> None:
    args = build_h264_pipe_args(Path("input.mkv"), start_time=8.25)

    assert args[args.index("-ss") + 1] == "8.250"
    assert args[-1] == "pipe:1"


@pytest.mark.asyncio
async def test_live_hls_segment_supports_range(sample_root: Path) -> None:
    hls_key = "0" * 40
    segment_dir = sample_root / ".cache" / "live-hls" / hls_key
    segment_dir.mkdir(parents=True)
    (segment_dir / "segment-00000.ts").write_bytes(b"0123456789")

    async for client in make_client(sample_root):
        response = await client.get(
            f"/api/transcode-live-hls/segment/{hls_key}/segment-00000.ts",
            headers={"Range": "bytes=2-5"},
        )

        assert response.status_code == 206
        assert response.headers["content-range"] == "bytes 2-5/10"
        assert response.headers["accept-ranges"] == "bytes"
        assert response.content == b"2345"


def test_cache_root_uses_config_dir(tmp_path: Path) -> None:
    assert resolve_cache_root(tmp_path, {}) == tmp_path / ".cache"
    assert resolve_cache_root(tmp_path, {"cache": {"dir": "runtime-cache"}}) == tmp_path / "runtime-cache"


def test_assets_root_defaults_to_project_root(tmp_path: Path) -> None:
    assert resolve_assets_root(tmp_path, {}) == tmp_path
    assert resolve_assets_root(tmp_path, {"assets": {"dir": "library"}}) == tmp_path / "library"


def test_admin_database_defaults_to_cache_root(tmp_path: Path) -> None:
    cache_root = tmp_path / ".cache"
    assert resolve_admin_database_path(tmp_path, cache_root, {}) == cache_root / "admin.sqlite3"
    assert resolve_admin_database_path(tmp_path, cache_root, {"admin": {"database": "runtime/admin.db"}}) == (
        tmp_path / "runtime" / "admin.db"
    )


def test_legacy_cache_paths_migrate_to_cache_root(tmp_path: Path) -> None:
    (tmp_path / ".video-index.json").write_text("[]", encoding="utf-8")
    (tmp_path / ".video-codec-cache.json").write_text("{}", encoding="utf-8")
    legacy_thumb = tmp_path / ".thumb-cache"
    legacy_thumb.mkdir()
    (legacy_thumb / "sample.jpg").write_bytes(b"thumb")

    migrate_legacy_cache_paths(tmp_path)

    assert (tmp_path / ".cache" / "video-index.json").exists()
    assert (tmp_path / ".cache" / "video-codec-cache.json").exists()
    assert (tmp_path / ".cache" / "thumb" / "sample.jpg").exists()
    assert not (tmp_path / ".video-index.json").exists()
    assert not legacy_thumb.exists()


def test_scan_excludes_configured_cache_dir(tmp_path: Path) -> None:
    (tmp_path / "config.json").write_text('{"cache":{"dir":"runtime-cache"}}', encoding="utf-8")
    assets_dir = tmp_path / "assets"
    assets_dir.mkdir()
    (assets_dir / "real.mp4").write_bytes(b"video")
    cache_dir = tmp_path / "runtime-cache" / "transcode"
    cache_dir.mkdir(parents=True)
    (cache_dir / "cached.mp4").write_bytes(b"cached")

    service = ApplicationContainer(root_dir=tmp_path)
    files = service._scan_video_files()
    service.close()

    assert [item["relativePath"] for item in files] == ["assets/real.mp4"]
