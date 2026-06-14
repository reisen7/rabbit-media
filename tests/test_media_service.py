import asyncio
import json
import sqlite3
import shutil
from pathlib import Path
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient

from app.container import ApplicationContainer
from app.server import create_app
from app.infrastructure.subtitle_service import (
    SubtitleService,
    parse_srt_cues,
)
from app.infrastructure import video_import_service
from app.services.playback_service import request_base_url_for_lan
from app.infrastructure.ffmpeg_transcode_service import (
    build_h264_hls_args,
    build_h264_pipe_args,
)
from app.services.tagging import build_video_tags
from app.config import load_app_config
from tools.migrate_cache_paths import migrate_legacy_cache_paths


def write_static_files(root: Path) -> None:
    static = root / "static"
    static.mkdir()
    admin_static = static / "admin"
    admin_static.mkdir()
    (static / "index.html").write_text(
        "<!doctype html><title>test</title>", encoding="utf-8"
    )
    (admin_static / "index.html").write_text(
        "<!doctype html><title>admin</title>", encoding="utf-8"
    )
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
        async with AsyncClient(
            transport=transport, base_url="http://testserver"
        ) as client:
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
    (tmp_path / "config.json").write_text(
        '{"cache":{"dir":"runtime-cache"}}', encoding="utf-8"
    )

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
    (tmp_path / "config.json").write_text(
        '{"assets":{"dir":"library"}}', encoding="utf-8"
    )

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
        response = await client.get(
            "/api/stream?file=assets/sample.mp4", headers={"Range": "bytes=0-9"}
        )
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


def test_cast_lan_base_url_replaces_localhost(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "app.services.playback_service.local_lan_ip",
        lambda: "192.168.1.20",
    )

    assert request_base_url_for_lan("localhost:3000") == "http://192.168.1.20:3000"
    assert request_base_url_for_lan("127.0.0.1:8080") == "http://192.168.1.20:8080"
    assert request_base_url_for_lan("192.168.1.9:3000") == "http://192.168.1.9:3000"


@pytest.mark.asyncio
async def test_cast_play_uses_indexed_video_and_lan_url(
    sample_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "app.services.playback_service.local_lan_ip",
        lambda: "192.168.1.20",
    )

    class FakeCastGateway:
        def __init__(self) -> None:
            self.calls = []

        def discover(self, timeout: float = 2.0):
            return [{"id": "tv", "name": "Living Room", "location": "http://tv/desc.xml"}]

        def play(self, device_id: str, media_url: str, title: str, mime_type: str):
            self.calls.append((device_id, media_url, title, mime_type))
            return {
                "status": "playing",
                "device": {"id": device_id, "name": "Living Room", "location": "http://tv/desc.xml"},
                "url": media_url,
            }

    async for client in make_client(sample_root):
        service = client._transport.app.state.media_service
        fake_gateway = FakeCastGateway()
        service.playback.cast_gateway = fake_gateway

        devices = await client.get("/api/cast/devices?timeout=0.5")
        assert devices.status_code == 200
        assert devices.json()["devices"][0]["name"] == "Living Room"

        played = await client.post(
            "/api/cast/play",
            headers={"Host": "localhost:3000"},
            json={"file": "assets/sample.mp4", "deviceId": "tv"},
        )

        assert played.status_code == 200
        assert played.json()["status"] == "playing"
        assert fake_gateway.calls[0][0] == "tv"
        assert fake_gateway.calls[0][1].startswith("http://192.168.1.20:3000/")
        assert "localhost" not in fake_gateway.calls[0][1]
        assert "assets%2Fsample.mp4" in fake_gateway.calls[0][1]
        assert str(sample_root) not in played.text


@pytest.mark.asyncio
async def test_resolve_recommend_and_tags(sample_root: Path) -> None:
    async for client in make_client(sample_root):
        resolved = await client.post(
            "/api/videos/resolve", json={"files": ["assets/sample.mp4", "missing.mp4"]}
        )
        assert resolved.status_code == 200
        assert len(resolved.json()["videos"]) == 1

        recommended = await client.post(
            "/api/videos/recommend", json={"watched": [], "limit": 3}
        )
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

        bad_login = await client.post(
            "/api/admin/login", json={"username": "admin", "password": "bad"}
        )
        assert bad_login.status_code == 401

        login = await client.post(
            "/api/admin/login", json={"username": "admin", "password": "admin"}
        )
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

        status = await client.get(
            "/api/admin/videos/status?file=assets/sample.mp4", headers=headers
        )
        assert status.status_code == 200
        assert status.json()["relativePath"] == "assets/sample.mp4"
        assert "transcode" in status.json()
        assert "subtitles" in status.json()
        assert "aiTags" in status.json()

        traversal = await client.get(
            "/api/admin/videos/status?file=../config.json", headers=headers
        )
        assert traversal.status_code == 404

        reindex = await client.post("/api/admin/videos/reindex", headers=headers)
        assert reindex.status_code == 200
        assert reindex.json()["total"] == 1

        logout = await client.post("/api/admin/logout", headers=headers)
        assert logout.status_code == 200
        after_logout = await client.get("/api/admin/me", headers=headers)
        assert after_logout.status_code == 401


@pytest.mark.asyncio
async def test_admin_video_trash_restore_and_permanent_delete(sample_root: Path) -> None:
    async for client in make_client(sample_root):
        login = await client.post(
            "/api/admin/login", json={"username": "admin", "password": "admin"}
        )
        token = login.json()["token"]
        headers = {"Authorization": f"Bearer {token}"}
        original = sample_root / "assets" / "sample.mp4"

        delete = await client.post(
            "/api/admin/videos/delete",
            headers=headers,
            json={"files": ["assets/sample.mp4"]},
        )
        assert delete.status_code == 200
        assert delete.json()["deleted"] == 1
        assert delete.json()["trash"]["total"] == 1
        assert not original.exists()

        videos_after_delete = await client.get("/api/admin/videos?limit=5", headers=headers)
        assert videos_after_delete.status_code == 200
        assert videos_after_delete.json()["total"] == 0

        stream = await client.get("/api/stream?file=assets/sample.mp4")
        assert stream.status_code == 404

        trash = await client.get("/api/admin/trash?limit=5", headers=headers)
        assert trash.status_code == 200
        assert trash.json()["total"] == 1
        assert str(sample_root) not in trash.text
        trash_item = trash.json()["items"][0]
        assert trash_item["relativePath"] == "assets/sample.mp4"

        restore = await client.post(
            "/api/admin/trash/restore",
            headers=headers,
            json={"ids": [trash_item["id"]]},
        )
        assert restore.status_code == 200
        assert restore.json()["restored"] == 1
        assert restore.json()["trash"]["total"] == 0
        assert original.exists()

        videos_after_restore = await client.get("/api/admin/videos?limit=5", headers=headers)
        assert videos_after_restore.status_code == 200
        assert videos_after_restore.json()["total"] == 1

        delete_again = await client.post(
            "/api/admin/videos/delete",
            headers=headers,
            json={"files": ["assets/sample.mp4"]},
        )
        assert delete_again.status_code == 200

        trash_again = await client.get("/api/admin/trash?limit=5", headers=headers)
        trash_item = trash_again.json()["items"][0]
        permanent_delete = await client.post(
            "/api/admin/trash/delete",
            headers=headers,
            json={"ids": [trash_item["id"]]},
        )
        assert permanent_delete.status_code == 200
        assert permanent_delete.json()["deleted"] == 1
        assert permanent_delete.json()["trash"]["total"] == 0
        assert not original.exists()

        trash_empty = await client.get("/api/admin/trash?limit=5", headers=headers)
        assert trash_empty.status_code == 200
        assert trash_empty.json()["total"] == 0


@pytest.mark.asyncio
async def test_admin_video_import_upload_and_page_parse(
    sample_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class FakeUrlResponse:
        def __init__(self, body: bytes) -> None:
            self.body = body
            self.offset = 0

        def __enter__(self):
            return self

        def __exit__(self, _exc_type, _exc, _traceback):
            return False

        def read(self, _size: int = -1) -> bytes:
            if self.offset >= len(self.body):
                return b""
            size = _size if _size and _size > 0 else len(self.body)
            chunk = self.body[self.offset : self.offset + size]
            self.offset += len(chunk)
            return chunk

    def fake_urlopen(url_request: Any, timeout: int = 0) -> FakeUrlResponse:
        url = url_request.full_url if hasattr(url_request, "full_url") else str(url_request)
        if url.endswith("/media/remote.mp4"):
            return FakeUrlResponse(b"remote-video")
        if url.endswith("/player-page"):
            return FakeUrlResponse(
                b"<html><body>"
                b'<iframe src="/player/?url=https%3A%2F%2Fcdn.example.test%2Fhls%2Fmovie.m3u8"></iframe>'
                b"<script>var player_data={\"url\":\"https:\\/\\/cdn.example.test\\/hls\\/movie.m3u8\"};</script>"
                b"</body></html>"
            )
        if url.endswith("/encoded-player-page"):
            return FakeUrlResponse(
                (
                    "<html><body><script>"
                    "function play(url) { $.ajax({url: '/source/', data: {'id': url}, type: 'POST'}); }"
                    "function decryptDict(e){return e;}"
                    "var urlList = decryptDict({'tpvsdf':['#]v:2dg]v6c61)3*#'],"
                    "'vsm`mjtu':[[{'tje':'23456','obnf':'#]v:2dg]v6c61]v9e55]v7f:1#','ujumf':'#]v8c3d12]v:7d7#'}]]});"
                    "</script></body></html>"
                ).encode("utf-8")
            )
        if url.endswith("/source/"):
            return FakeUrlResponse(b"https://cdn.example.test/hls/from-source.m3u8")
        return FakeUrlResponse(
            b'<html><body>'
            b'<a href="/media/remote.mp4">video</a>'
            b'<a href="magnet:?xt=urn:btih:abcdef&dn=sample">magnet</a>'
            b"</body></html>"
        )

    class FakeOpener:
        def open(self, url_request: Any, timeout: int = 0) -> FakeUrlResponse:
            return fake_urlopen(url_request, timeout)

    monkeypatch.setattr(video_import_service.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(
        video_import_service.request,
        "build_opener",
        lambda *_args, **_kwargs: FakeOpener(),
    )

    async for client in make_client(sample_root):
        login = await client.post(
            "/api/admin/login", json={"username": "admin", "password": "admin"}
        )
        token = login.json()["token"]
        headers = {"Authorization": f"Bearer {token}"}

        upload = await client.post(
            "/api/admin/import/upload?filename=added.mp4&targetDir=imports",
            headers={**headers, "Content-Type": "application/octet-stream"},
            content=b"uploaded-video",
        )

        assert upload.status_code == 200
        assert upload.json()["item"]["relativePath"] == "imports/added.mp4"
        assert (sample_root / "imports" / "added.mp4").read_bytes() == b"uploaded-video"

        videos = await client.get("/api/admin/videos?limit=10", headers=headers)
        assert videos.status_code == 200
        assert videos.json()["total"] == 2
        assert any(
            item["relativePath"] == "imports/added.mp4"
            for item in videos.json()["videos"]
        )

        traversal = await client.post(
            "/api/admin/import/upload?filename=bad.mp4&targetDir=../outside",
            headers={**headers, "Content-Type": "application/octet-stream"},
            content=b"bad",
        )
        assert traversal.status_code == 400

        parsed = await client.post(
            "/api/admin/import/page/parse",
            headers=headers,
            json={"url": "https://example.test/watch"},
        )
        assert parsed.status_code == 200
        candidates = parsed.json()["candidates"]
        assert any(item["type"] == "url" and item["url"].endswith("/media/remote.mp4") for item in candidates)
        assert any(item["type"] == "magnet" for item in candidates)

        player_page = await client.post(
            "/api/admin/import/page/parse",
            headers=headers,
            json={"url": "https://example.test/player-page"},
        )
        assert player_page.status_code == 200
        player_candidates = player_page.json()["candidates"]
        assert any(
            item["type"] == "url"
            and item["url"] == "https://cdn.example.test/hls/movie.m3u8"
            for item in player_candidates
        )

        encoded_player_page = await client.post(
            "/api/admin/import/page/parse",
            headers=headers,
            json={"url": "https://example.test/encoded-player-page"},
        )
        assert encoded_player_page.status_code == 200
        encoded_candidates = encoded_player_page.json()["candidates"]
        assert any(
            item["type"] == "url"
            and item["url"] == "https://cdn.example.test/hls/from-source.m3u8"
            and "量子" in item["name"]
            for item in encoded_candidates
        )

        class FakeCompletedProcess:
            returncode = 0
            stdout = json.dumps(
                {
                    "title": "B站测试视频",
                    "ext": "mp4",
                    "webpage_url": "https://www.bilibili.com/video/BV1test",
                }
            )
            stderr = ""

        def fake_run(*_args: Any, **_kwargs: Any) -> FakeCompletedProcess:
            return FakeCompletedProcess()

        monkeypatch.setattr(video_import_service.subprocess, "run", fake_run)
        bilibili_page = await client.post(
            "/api/admin/import/page/parse",
            headers=headers,
            json={"url": "https://www.bilibili.com/video/BV1test"},
        )
        assert bilibili_page.status_code == 200
        bilibili_candidates = bilibili_page.json()["candidates"]
        assert bilibili_candidates[0]["downloader"] == "yt-dlp"
        assert bilibili_candidates[0]["name"] == "B站测试视频.mp4"

        direct = await client.post(
            "/api/admin/import/url",
            headers=headers,
            json={"url": "https://example.test/media/remote.mp4", "targetDir": "imports"},
        )
        assert direct.status_code == 200
        assert direct.json()["job"]["status"] == "queued"

        for _ in range(30):
            jobs = await client.get("/api/admin/import/jobs", headers=headers)
            assert jobs.status_code == 200
            if any(job["status"] == "completed" for job in jobs.json()["jobs"]):
                break
            await asyncio.sleep(0.05)

        assert (sample_root / "imports" / "remote.mp4").read_bytes() == b"remote-video"

        bad_magnet = await client.post(
            "/api/admin/import/magnet",
            headers=headers,
            json={"magnet": "not-a-magnet", "targetDir": "imports"},
        )
        assert bad_magnet.status_code == 400

        incomplete_magnet = await client.post(
            "/api/admin/import/magnet",
            headers=headers,
            json={"magnet": "magnet:?dn=sample", "targetDir": "imports"},
        )
        assert incomplete_magnet.status_code == 400


def test_magnet_import_records_downloaded_files_before_removing_handle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class FakeAddTorrentParams:
        def __init__(self) -> None:
            self.trackers = []
            self.save_path = ""

    class FakeStatus:
        has_metadata = True
        is_finished = True
        progress = 1.0
        download_rate = 0
        total_done = 32_400_000
        total_wanted = 32_400_000
        num_peers = 1

    class FakeFiles:
        paths = [
            "cover.gif",
            "skipped.mp4",
            "selected.mp4",
            "poster.png",
        ]
        sizes = [1017900, 26700000, 32400000, 593000]

        def file_path(self, index: int) -> str:
            return self.paths[index]

        def file_size(self, index: int) -> int:
            return self.sizes[index]

    class FakeTorrentInfo:
        def __init__(self) -> None:
            self._files = FakeFiles()

        def num_files(self) -> int:
            return len(self._files.paths)

        def files(self) -> FakeFiles:
            return self._files

        def total_size(self) -> int:
            return sum(self._files.sizes)

    class FakeHandle:
        def __init__(self) -> None:
            self.invalid = False
            self.priorities = [1, 1, 1, 1]

        def resume(self) -> None:
            pass

        def status(self) -> FakeStatus:
            if self.invalid:
                raise RuntimeError("invalid torrent handle used [libtorrent:20]")
            return FakeStatus()

        def torrent_file(self) -> FakeTorrentInfo:
            if self.invalid:
                raise RuntimeError("invalid torrent handle used [libtorrent:20]")
            return FakeTorrentInfo()

        def file_priority(self, index: int, value=None) -> int:
            if self.invalid:
                raise RuntimeError("invalid torrent handle used [libtorrent:20]")
            if value is not None:
                self.priorities[index] = value
            return self.priorities[index]

    class FakeSession:
        def __init__(self, handle: FakeHandle) -> None:
            self.handle = handle
            self.removed = False
            self.last_params = None

        def add_torrent(self, _params: FakeAddTorrentParams) -> FakeHandle:
            self.last_params = _params
            return self.handle

        def remove_torrent(self, handle: FakeHandle) -> None:
            self.removed = True
            handle.invalid = True

    fake_handle = FakeHandle()
    fake_session = FakeSession(fake_handle)
    monkeypatch.setattr(
        video_import_service.lt,
        "parse_magnet_uri",
        lambda _value: FakeAddTorrentParams(),
    )

    assets_root = tmp_path / "assets"
    cache_root = tmp_path / ".cache"
    assets_root.mkdir()
    cache_root.mkdir()
    (cache_root / "tracker_sources.json").write_text(
        json.dumps(
            {
                "sources": [
                    {
                        "id": "global",
                        "url": "https://example.test/trackers.txt",
                        "trackers": [
                            "udp://tracker.example.test:1337/announce",
                            "https://tracker.example.test/announce",
                        ],
                        "error": None,
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    service = video_import_service.AdminVideoImportService(assets_root, cache_root)
    service._lt_session = fake_session

    created = service.create_magnet_job(
        "magnet:?xt=urn:btih:21A36BBE4CD615A740C71BA3DA5A7C40A0BD1606",
        "imports",
        [2],
    )
    completed = service.run_magnet_job(created["id"])

    assert completed["status"] == "completed"
    assert completed["error"] is None
    assert completed["trackerCount"] == 2
    assert fake_session.last_params.trackers == [
        "udp://tracker.example.test:1337/announce",
        "https://tracker.example.test/announce",
    ]
    assert completed["downloadedFiles"] == ["selected.mp4"]
    assert fake_session.removed is True
    assert created["id"] not in service.active_handles


@pytest.mark.asyncio
async def test_admin_password_is_hashed_in_sqlite_and_can_be_changed(
    sample_root: Path,
) -> None:
    async for client in make_client(sample_root):
        database = sample_root / ".cache" / "admin.sqlite3"
        assert database.exists()
        with sqlite3.connect(database) as connection:
            row = connection.execute(
                "SELECT username, password_hash FROM admin_users"
            ).fetchone()

        assert row[0] == "admin"
        assert row[1] != "admin"
        assert row[1].startswith("pbkdf2_sha256$")

        login = await client.post(
            "/api/admin/login", json={"username": "admin", "password": "admin"}
        )
        token = login.json()["token"]
        headers = {"Authorization": f"Bearer {token}"}

        changed = await client.post(
            "/api/admin/password",
            headers=headers,
            json={"currentPassword": "admin", "newPassword": "newpass"},
        )
        assert changed.status_code == 200

        old_login = await client.post(
            "/api/admin/login", json={"username": "admin", "password": "admin"}
        )
        assert old_login.status_code == 401

        new_login = await client.post(
            "/api/admin/login", json={"username": "admin", "password": "newpass"}
        )
        assert new_login.status_code == 200


@pytest.mark.asyncio
async def test_embedded_subtitle_generator_contract(
    sample_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fake_generator(**kwargs: Any) -> None:
        kwargs["raw_srt_path"].write_text(
            "1\n00:00:00,000 --> 00:00:00,500\nraw\n\n", encoding="utf-8"
        )
        kwargs["translated_srt_path"].write_text(
            "1\n00:00:00,000 --> 00:00:00,500\ntranslated\n\n",
            encoding="utf-8",
        )
        kwargs["progress"]("success")

    monkeypatch.setattr(
        "app.infrastructure.subtitle_service.run_auto_ai_subtitle_job",
        fake_generator,
    )

    async for client in make_client(sample_root):
        prepare = await client.post(
            "/api/subtitles/prepare?file=assets/sample.mp4&lang=en"
        )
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
async def test_ai_tag_cache_endpoints_support_prefix_and_status(
    sample_root: Path,
) -> None:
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
        kwargs["raw_srt_path"].write_text(
            "1\n00:00:00,000 --> 00:00:00,500\nraw\n\n", encoding="utf-8"
        )
        kwargs["translated_srt_path"].write_text(
            "1\n00:00:00,000 --> 00:00:00,500\ntranslated\n\n",
            encoding="utf-8",
        )
        kwargs["progress"]("success")

    monkeypatch.setattr(
        "app.infrastructure.subtitle_service.run_auto_ai_subtitle_job",
        fake_generator,
    )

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


def test_subtitle_device_uses_whisper_config(tmp_path: Path) -> None:
    # Test with GPU enabled
    config_dir = tmp_path / "config_gpu"
    config_dir.mkdir()
    (config_dir / "config.json").write_text(
        '{"whisper": {"gpu": true, "device": 0}}', encoding="utf-8"
    )
    app_config = load_app_config(config_dir)
    assert app_config.subtitles.device == "cuda:0"

    # Test with GPU disabled
    config_dir2 = tmp_path / "config_cpu"
    config_dir2.mkdir()
    (config_dir2 / "config.json").write_text(
        '{"whisper": {"gpu": false, "device": 0}}', encoding="utf-8"
    )
    app_config2 = load_app_config(config_dir2)
    assert app_config2.subtitles.device == "cpu"

    # Test with explicit device override
    config_dir3 = tmp_path / "config_override"
    config_dir3.mkdir()
    (config_dir3 / "config.json").write_text(
        '{"subtitles": {"device": "cpu"}, "whisper": {"gpu": true}}', encoding="utf-8"
    )
    app_config3 = load_app_config(config_dir3)
    assert app_config3.subtitles.device == "cpu"


def test_tag_keywords_use_config(tmp_path: Path) -> None:
    # Test with empty config
    config_dir = tmp_path / "config_empty_tags"
    config_dir.mkdir()
    (config_dir / "config.json").write_text("{}", encoding="utf-8")
    app_config = load_app_config(config_dir)
    assert app_config.tags.keywords == []

    # Test with configured keywords
    config_dir2 = tmp_path / "config_tags"
    config_dir2.mkdir()
    config_json = {
        "tags": {
            "keywords": [
                {"tag": "自定义", "keywords": ["needle"]},
                {"tag": "单词默认"},
            ]
        }
    }
    import json

    (config_dir2 / "config.json").write_text(json.dumps(config_json), encoding="utf-8")
    app_config2 = load_app_config(config_dir2)

    # Extract tag keywords in tuple format for compatibility
    tag_keywords = [(kw.tag, kw.keywords) for kw in app_config2.tags.keywords]

    item = {
        "relativePath": "assets/needle/sample.mp4",
        "name": "sample.mp4",
        "extension": ".mp4",
        "size": 1024,
    }

    tags = build_video_tags(item, {}, tag_keywords)

    assert "自定义" in tags


def test_subtitle_languages_use_config(tmp_path: Path) -> None:
    # Test with empty config
    config_dir = tmp_path / "config_empty_langs"
    config_dir.mkdir()
    (config_dir / "config.json").write_text("{}", encoding="utf-8")
    app_config = load_app_config(config_dir)
    assert app_config.subtitles.languages == {"auto"}

    # Test with configured languages
    config_dir2 = tmp_path / "config_langs"
    config_dir2.mkdir()
    (config_dir2 / "config.json").write_text(
        '{"subtitles": {"languages": ["ja", "zh-Hans"]}}', encoding="utf-8"
    )
    app_config2 = load_app_config(config_dir2)
    assert app_config2.subtitles.languages == {"auto", "ja", "zh-Hans"}


def test_subtitle_target_language_uses_flat_config(tmp_path: Path) -> None:
    service = SubtitleService(
        tmp_path, load_app_config(tmp_path), tmp_path / "subtitles"
    )
    assert service.target_language == "zh"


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
    # Test with empty config
    config_dir = tmp_path / "config_cache_default"
    config_dir.mkdir()
    (config_dir / "config.json").write_text("{}", encoding="utf-8")
    app_config = load_app_config(config_dir)
    assert app_config.cache_root == config_dir / ".cache"

    # Test with configured cache dir
    config_dir2 = tmp_path / "config_cache_custom"
    config_dir2.mkdir()
    (config_dir2 / "config.json").write_text(
        '{"cache": {"dir": "runtime-cache"}}', encoding="utf-8"
    )
    app_config2 = load_app_config(config_dir2)
    assert app_config2.cache_root == config_dir2 / "runtime-cache"


def test_assets_root_defaults_to_project_root(tmp_path: Path) -> None:
    # Test with empty config
    config_dir = tmp_path / "config_assets_default"
    config_dir.mkdir()
    (config_dir / "config.json").write_text("{}", encoding="utf-8")
    app_config = load_app_config(config_dir)
    assert app_config.assets_root == config_dir

    # Test with configured assets dir
    config_dir2 = tmp_path / "config_assets_custom"
    config_dir2.mkdir()
    (config_dir2 / "config.json").write_text(
        '{"assets": {"dir": "library"}}', encoding="utf-8"
    )
    app_config2 = load_app_config(config_dir2)
    assert app_config2.assets_root == config_dir2 / "library"


def test_admin_database_defaults_to_cache_root(tmp_path: Path) -> None:
    # Test with empty config
    config_dir = tmp_path / "config_admin_default"
    config_dir.mkdir()
    (config_dir / "config.json").write_text("{}", encoding="utf-8")
    app_config = load_app_config(config_dir)
    assert app_config.admin_database_path == config_dir / ".cache" / "admin.sqlite3"

    # Test with configured admin database
    config_dir2 = tmp_path / "config_admin_custom"
    config_dir2.mkdir()
    (config_dir2 / "config.json").write_text(
        '{"admin": {"database": "runtime/admin.db"}}', encoding="utf-8"
    )
    app_config2 = load_app_config(config_dir2)
    assert app_config2.admin_database_path == config_dir2 / "runtime" / "admin.db"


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
    (tmp_path / "config.json").write_text(
        '{"cache":{"dir":"runtime-cache"}}', encoding="utf-8"
    )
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
