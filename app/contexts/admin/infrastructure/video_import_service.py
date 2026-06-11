import asyncio
import re
import shutil
import subprocess
import time
import uuid
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, AsyncIterable, Dict, List, Optional
from urllib import request
from urllib.parse import unquote, urljoin, urlparse

import libtorrent as lt

from app.support.media_types import EXCLUDED_DIRS, VIDEO_EXTENSIONS
from app.support.utils import now_iso, resolve_safe_path


DIRECT_VIDEO_EXTENSIONS = VIDEO_EXTENSIONS
MAX_PAGE_BYTES = 2 * 1024 * 1024


class AdminVideoImportService:
    """Administrator-only video import operations."""

    def __init__(self, assets_root: Path, cache_root: Path) -> None:
        self.assets_root = assets_root
        self.cache_root = cache_root
        self.jobs: Dict[str, Dict[str, Any]] = {}
        self.active_processes: Dict[str, subprocess.Popen] = {}
        self._lt_session: Optional[lt.session] = None
        self.active_handles: Dict[str, lt.torrent_handle] = {}

    @property
    def lt_session(self) -> lt.session:
        if self._lt_session is None:
            self._lt_session = lt.session()
            self._lt_session.listen_on(6881, 6891)
        return self._lt_session

    async def save_upload(
        self,
        filename: str,
        target_dir: str,
        chunks: AsyncIterable[bytes],
    ) -> Dict[str, Any]:
        target_path = self._new_target_path(filename, target_dir)
        target_path.parent.mkdir(parents=True, exist_ok=True)
        size = 0
        try:
            with target_path.open("wb") as output:
                async for chunk in chunks:
                    if not chunk:
                        continue
                    size += len(chunk)
                    await asyncio.to_thread(output.write, chunk)
        except Exception:
            try:
                target_path.unlink()
            except OSError:
                pass
            raise
        return {
            "status": "ready",
            "name": target_path.name,
            "relativePath": target_path.relative_to(self.assets_root).as_posix(),
            "size": size,
        }

    def parse_page(self, page_url: str) -> Dict[str, Any]:
        url = self._validated_web_url(page_url)
        html = self._fetch_text(url)
        parser = _CandidateParser(url)
        parser.feed(html)
        candidates = _dedupe_candidates(parser.candidates)
        return {"url": url, "candidates": candidates}

    def create_url_job(
        self,
        url: str,
        target_dir: str,
        filename: Optional[str] = None,
    ) -> Dict[str, Any]:
        validated_url = self._validated_web_url(url)
        job_id = uuid.uuid4().hex
        name = filename or _filename_from_url(validated_url)
        target_path = self._new_target_path(name, target_dir)
        job = self._new_job(
            job_id,
            "url",
            {
                "source": validated_url,
                "targetDir": self._normalized_target_dir(target_dir),
                "filename": target_path.name,
                "relativePath": target_path.relative_to(self.assets_root).as_posix(),
            },
        )
        self.jobs[job_id] = job
        return dict(job)

    def run_url_job(self, job_id: str) -> Dict[str, Any]:
        job = self._job_or_error(job_id)
        target_path = self.assets_root / job["relativePath"]
        try:
            self._mark_job(job, "running")
            self._download_url_to_path(job["source"], target_path)
            job["size"] = target_path.stat().st_size
            self._mark_job(job, "completed")
        except Exception as error:
            try:
                target_path.unlink()
            except OSError:
                pass
            self._mark_job(job, "failed", str(error))
        return dict(job)

    def create_magnet_job(self, magnet: str, target_dir: str) -> Dict[str, Any]:
        value = str(magnet or "").strip()
        if not value.lower().startswith("magnet:?"):
            raise ValueError("Invalid magnet link")

        normalized_target_dir = self._normalized_target_dir(target_dir)
        target_path = self._target_dir(normalized_target_dir)
        target_path.mkdir(parents=True, exist_ok=True)
        job_id = uuid.uuid4().hex
        job = self._new_job(
            job_id,
            "magnet",
            {
                "source": value,
                "targetDir": normalized_target_dir,
                "downloader": "libtorrent",
            },
        )
        self.jobs[job_id] = job
        return dict(job)

    def run_magnet_job(self, job_id: str) -> Dict[str, Any]:
        job = self._job_or_error(job_id)
        target_path = self._target_dir(job["targetDir"])

        params = lt.parse_magnet_uri(job["source"])
        params.save_path = str(target_path)

        handle = self.lt_session.add_torrent(params)
        handle.resume()
        self.active_handles[job_id] = handle

        try:
            self._mark_job(job, "running")

            # Wait for metadata (magnet links need DHT/PEX to fetch it)
            deadline = time.monotonic() + 120
            while not handle.status().has_metadata:
                if job_id not in self.active_handles:
                    return dict(job)
                if time.monotonic() > deadline:
                    raise RuntimeError("Timed out waiting for torrent metadata")
                time.sleep(1)

            # Only download video files, skip everything else
            torrent_info = handle.torrent_file()
            for i in range(torrent_info.num_files()):
                ext = Path(torrent_info.files().file_path(i)).suffix.lower()
                if ext not in VIDEO_EXTENSIONS:
                    handle.file_priority(i, 0)

            # Wait for download to complete
            while not handle.status().is_finished:
                if job_id not in self.active_handles:
                    return dict(job)
                s = handle.status()
                job["progress"] = round(s.progress * 100, 1)
                job["downloadRate"] = s.download_rate
                job["updatedAt"] = now_iso()
                time.sleep(2)

            self.lt_session.remove_torrent(handle)
            self._mark_job(job, "completed")
        except Exception as error:
            try:
                self.lt_session.remove_torrent(handle)
            except Exception:
                pass
            self._mark_job(job, "failed", str(error))
        finally:
            self.active_handles.pop(job_id, None)

        return dict(job)

    def list_jobs(self, limit: int = 50) -> Dict[str, Any]:
        jobs = sorted(
            self.jobs.values(), key=lambda item: item["createdAt"], reverse=True
        )
        return {"jobs": [dict(item) for item in jobs[:limit]]}

    def get_job(self, job_id: str) -> Optional[Dict[str, Any]]:
        job = self.jobs.get(job_id)
        return dict(job) if job else None

    def close(self) -> None:
        for job_id, handle in list(self.active_handles.items()):
            try:
                self.lt_session.remove_torrent(handle)
            except Exception:
                pass
        self.active_handles.clear()
        for process in list(self.active_processes.values()):
            if process.poll() is None:
                process.terminate()
        self.active_processes.clear()

    def _fetch_text(self, url: str) -> str:
        req = request.Request(url, headers={"User-Agent": "RabbitMedia/1.0"})
        with request.urlopen(req, timeout=12) as response:
            raw = response.read(MAX_PAGE_BYTES + 1)
        if len(raw) > MAX_PAGE_BYTES:
            raise ValueError("Page is too large")
        return raw.decode("utf-8", errors="replace")

    def _download_url_to_path(self, url: str, target_path: Path) -> None:
        target_path.parent.mkdir(parents=True, exist_ok=True)
        req = request.Request(url, headers={"User-Agent": "RabbitMedia/1.0"})
        with request.urlopen(req, timeout=30) as response:
            with target_path.open("wb") as output:
                while True:
                    chunk = response.read(1024 * 512)
                    if not chunk:
                        break
                    output.write(chunk)

    def _new_target_path(self, filename: str, target_dir: str) -> Path:
        safe_name = _safe_filename(filename)
        if Path(safe_name).suffix.lower() not in VIDEO_EXTENSIONS:
            raise ValueError("Unsupported video extension")
        target_dir_path = self._target_dir(target_dir)
        return _unique_path(target_dir_path / safe_name)

    def _normalized_target_dir(self, target_dir: str) -> str:
        value = str(target_dir or "imports").replace("\\", "/").strip().strip("/")
        return value or "imports"

    def _target_dir(self, target_dir: str) -> Path:
        normalized = self._normalized_target_dir(target_dir)
        parts = [part for part in normalized.split("/") if part]
        if any(part in {"..", "."} for part in parts):
            raise ValueError("Invalid target directory")
        if any(part in EXCLUDED_DIRS for part in parts):
            raise ValueError("Invalid target directory")
        resolved = resolve_safe_path(self.assets_root, normalized)
        if not resolved:
            raise ValueError("Invalid target directory")
        try:
            resolved.resolve().relative_to(self.cache_root.resolve())
            raise ValueError("Invalid target directory")
        except ValueError as error:
            if str(error) == "Invalid target directory":
                raise
        return resolved

    def _validated_web_url(self, value: str) -> str:
        url = str(value or "").strip()
        parsed = urlparse(url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("Invalid URL")
        return url

    def _new_job(
        self, job_id: str, job_type: str, values: Dict[str, Any]
    ) -> Dict[str, Any]:
        now = now_iso()
        return {
            "id": job_id,
            "type": job_type,
            "status": "queued",
            "createdAt": now,
            "updatedAt": now,
            "error": None,
            **values,
        }

    def _mark_job(
        self, job: Dict[str, Any], status: str, error: Optional[str] = None
    ) -> None:
        job["status"] = status
        job["updatedAt"] = now_iso()
        job["error"] = error

    def _job_or_error(self, job_id: str) -> Dict[str, Any]:
        job = self.jobs.get(job_id)
        if not job:
            raise ValueError("Import job not found")
        return job


class _CandidateParser(HTMLParser):
    def __init__(self, base_url: str) -> None:
        super().__init__()
        self.base_url = base_url
        self.candidates: List[Dict[str, str]] = []

    def handle_starttag(self, _tag: str, attrs: List[tuple]) -> None:
        for name, value in attrs:
            if name.lower() not in {"href", "src"} or not value:
                continue
            self._add_candidate(value)

    def handle_data(self, data: str) -> None:
        for magnet in re.findall(r"magnet:\?[^\s\"'<>]+", data or "", re.IGNORECASE):
            self._add_candidate(magnet)

    def _add_candidate(self, value: str) -> None:
        link = value.strip()
        if not link:
            return
        if link.lower().startswith("magnet:?"):
            self.candidates.append(
                {"type": "magnet", "url": link, "name": _magnet_name(link)}
            )
            return

        absolute = urljoin(self.base_url, link)
        parsed = urlparse(absolute)
        if parsed.scheme not in {"http", "https"}:
            return
        ext = Path(unquote(parsed.path)).suffix.lower()
        if ext not in DIRECT_VIDEO_EXTENSIONS:
            return
        self.candidates.append(
            {
                "type": "url",
                "url": absolute,
                "name": _filename_from_url(absolute),
            }
        )


def _dedupe_candidates(candidates: List[Dict[str, str]]) -> List[Dict[str, str]]:
    deduped = []
    seen = set()
    for item in candidates:
        url = item.get("url") or ""
        if not url or url in seen:
            continue
        seen.add(url)
        deduped.append(item)
    return deduped


def _safe_filename(value: str) -> str:
    name = Path(str(value or "")).name.strip()
    name = re.sub(r"[\\/:*?\"<>|\x00-\x1f]", "_", name)
    name = re.sub(r"\s+", " ", name).strip(" .")
    if not name:
        raise ValueError("Invalid filename")
    return name


def _filename_from_url(url: str) -> str:
    parsed = urlparse(url)
    name = _safe_filename(unquote(Path(parsed.path).name or "download.mp4"))
    if Path(name).suffix.lower() not in VIDEO_EXTENSIONS:
        raise ValueError("Unsupported video extension")
    return name


def _unique_path(path: Path) -> Path:
    if not path.exists():
        return path
    stem = path.stem
    suffix = path.suffix
    parent = path.parent
    for index in range(1, 1000):
        candidate = parent / f"{stem}-{index}{suffix}"
        if not candidate.exists():
            return candidate
    raise ValueError("Could not choose an available filename")


def _magnet_name(value: str) -> str:
    parsed = urlparse(value)
    query = parsed.query
    for part in query.split("&"):
        key, _, raw = part.partition("=")
        if key == "dn" and raw:
            return unquote(raw)
    return "magnet"


def _compact_log(stdout: Optional[str], stderr: Optional[str]) -> str:
    text = "\n".join(part for part in [stdout or "", stderr or ""] if part).strip()
    if len(text) <= 1200:
        return text
    return text[-1200:]
