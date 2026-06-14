import asyncio
import ast
import base64
import http.cookiejar
import html
import importlib.util
import re
import json
import shutil
import subprocess
import sys
import time
import uuid
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, AsyncIterable, Dict, List, Optional
from urllib import request
from urllib.parse import parse_qsl, unquote, urlencode, urljoin, urlparse

import libtorrent as lt

from app.models.admin import MagnetFileInfo, MagnetParseResult
from app.support.media_types import EXCLUDED_DIRS, VIDEO_EXTENSIONS
from app.support.utils import now_iso, resolve_safe_path


STREAM_VIDEO_EXTENSIONS = {".m3u8"}
DIRECT_VIDEO_EXTENSIONS = VIDEO_EXTENSIONS | STREAM_VIDEO_EXTENSIONS
MAX_PAGE_BYTES = 2 * 1024 * 1024
MAX_PLAYER_SOURCE_LOOKUPS = 40
EXTERNAL_PAGE_DOWNLOADER = "yt-dlp"


class AdminVideoImportService:
    """Administrator-only video import operations."""

    def __init__(self, assets_root: Path, cache_root: Path) -> None:
        self.assets_root = assets_root
        self.cache_root = cache_root
        self.jobs: Dict[str, Dict[str, Any]] = {}
        self.active_processes: Dict[str, subprocess.Popen] = {}
        self._lt_session: Optional[lt.session] = None
        self.active_handles: Dict[str, lt.torrent_handle] = {}
        self._url_opener_factory = lambda: request.build_opener(
            request.HTTPCookieProcessor(http.cookiejar.CookieJar())
        )

    @property
    def lt_session(self) -> lt.session:
        if self._lt_session is None:
            self._lt_session = lt.session()

            # Apply connectivity-friendly settings
            settings = self._lt_session.get_settings()
            settings["dht_bootstrap_nodes"] = (
                "router.bittorrent.com:6881,"
                "dht.transmissionbt.com:6881,"
                "router.utorrent.com:6881,"
                "dht.libtorrent.org:25401"
            )
            settings["allow_multiple_connections_per_ip"] = True
            self._lt_session.apply_settings(settings)

            # Use a wide port range to avoid ISP/firewall blocks
            self._lt_session.listen_on(6881, 7891)

            # Prefer RC4 encryption to avoid ISP DPI/throttling
            try:
                ps = lt.pe_settings()
                ps.out_enc_policy = lt.enc_policy.forced
                ps.in_enc_policy = lt.enc_policy.enabled
                ps.prefer_rc4 = True
                self._lt_session.set_pe_settings(ps)
            except Exception:
                pass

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
        if _is_bilibili_url(url):
            return {"url": url, "candidates": self._parse_external_video_page(url)}
        opener = self._url_opener_factory()
        html_text = _normalize_saved_view_source(self._fetch_text(url, opener=opener))
        parser = _CandidateParser(url)
        parser.feed(html_text)
        parser.candidates.extend(self._resolve_player_sources(url, html_text, opener))
        candidates = _dedupe_candidates(parser.candidates)
        return {"url": url, "candidates": candidates}

    def create_url_job(
        self,
        url: str,
        target_dir: str,
        filename: Optional[str] = None,
        downloader: Optional[str] = None,
    ) -> Dict[str, Any]:
        validated_url = self._validated_web_url(url)
        normalized_downloader = _normalized_url_downloader(downloader)
        job_id = uuid.uuid4().hex
        source_format = (
            EXTERNAL_PAGE_DOWNLOADER
            if normalized_downloader == EXTERNAL_PAGE_DOWNLOADER
            else _url_source_format(validated_url)
        )
        name = (
            _download_filename(validated_url, filename)
            if normalized_downloader != EXTERNAL_PAGE_DOWNLOADER
            else _download_filename_from_external_source(validated_url, filename)
        )
        target_path = self._new_target_path(name, target_dir)
        job = self._new_job(
            job_id,
            "url",
            {
                "source": validated_url,
                "sourceFormat": source_format,
                "downloader": normalized_downloader or "direct",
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
            if job.get("downloader") == EXTERNAL_PAGE_DOWNLOADER:
                self._download_external_video_to_path(
                    job_id, job["source"], target_path
                )
            elif job.get("sourceFormat") == "hls":
                self._download_hls_to_path(job_id, job["source"], target_path)
            else:
                self._download_url_to_path(job_id, job["source"], target_path)
            job["size"] = target_path.stat().st_size
            self._mark_job(job, "completed")
            job["progress"] = 100
        except Exception as error:
            try:
                target_path.unlink()
            except OSError:
                pass
            self._mark_job(job, "failed", str(error))
            job["progress"] = 0
        return dict(job)

    def parse_magnet(
        self, magnet: str, trackers: Optional[List[str]] = None
    ) -> Dict[str, Any]:
        """Parse a magnet link and return the torrent metadata for user selection."""
        value = _validated_magnet_link(magnet)

        # save_path is required by libtorrent before adding a torrent
        temp_dir = self.cache_root / "temp" / uuid.uuid4().hex
        temp_dir.mkdir(parents=True, exist_ok=True)
        params = lt.parse_magnet_uri(value)
        merged_trackers = self._merge_trackers(trackers)
        for t in merged_trackers:
            params.trackers.append(t)
        params.save_path = str(temp_dir)
        handle = self.lt_session.add_torrent(params)
        handle.resume()

        try:
            deadline = time.monotonic() + 300
            while not handle.status().has_metadata:
                if time.monotonic() > deadline:
                    raise RuntimeError("Timed out waiting for torrent metadata")
                time.sleep(1)

            torrent_info = handle.torrent_file()
            files = []
            for i in range(torrent_info.num_files()):
                file_path = torrent_info.files().file_path(i)
                file_size = torrent_info.files().file_size(i)
                is_video = Path(file_path).suffix.lower() in VIDEO_EXTENSIONS
                files.append(
                    MagnetFileInfo(
                        index=i,
                        path=file_path,
                        name=Path(file_path).name,
                        size=file_size,
                    )
                )

            result = MagnetParseResult(
                name=torrent_info.name() or _magnet_name(value),
                files=files,
                total_size=torrent_info.total_size(),
            )
            data = result.to_dict()
            data["trackerCount"] = len(merged_trackers)
        finally:
            try:
                self.lt_session.remove_torrent(handle)
            except Exception:
                pass
            try:
                if temp_dir.exists():
                    shutil.rmtree(temp_dir, ignore_errors=True)
            except Exception:
                pass

        return data

    def create_magnet_job(
        self,
        magnet: str,
        target_dir: str,
        selected_indices: Optional[List[int]] = None,
        trackers: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        value = _validated_magnet_link(magnet)

        normalized_target_dir = self._normalized_target_dir(target_dir)
        target_path = self._target_dir(normalized_target_dir)
        target_path.mkdir(parents=True, exist_ok=True)
        job_id = uuid.uuid4().hex
        merged_trackers = self._merge_trackers(trackers)
        job = self._new_job(
            job_id,
            "magnet",
            {
                "source": value,
                "targetDir": normalized_target_dir,
                "downloader": "libtorrent",
                "selectedIndices": selected_indices,
                "trackers": merged_trackers,
                "trackerCount": len(merged_trackers),
                "progress": 0,
                "downloadRate": 0,
                "downloaded": 0,
                "totalSize": 0,
                "connections": 0,
            },
        )
        self.jobs[job_id] = job
        return dict(job)

    def run_magnet_job(self, job_id: str) -> Dict[str, Any]:
        job = self._job_or_error(job_id)
        target_path = self._target_dir(job["targetDir"])

        params = lt.parse_magnet_uri(job["source"])
        params.save_path = str(target_path)
        job_trackers = job.get("trackers")
        if job_trackers:
            for tracker in job_trackers:
                t = str(tracker).strip()
                if t:
                    params.trackers.append(t)

        handle = self.lt_session.add_torrent(params)
        handle.resume()
        self.active_handles[job_id] = handle

        try:
            self._mark_job(job, "running")

            # Wait for metadata (magnet links need DHT/PEX to fetch it)
            deadline = time.monotonic() + 120
            while True:
                if job_id not in self.active_handles:
                    return dict(job)
                if handle.status().has_metadata:
                    break
                if time.monotonic() > deadline:
                    raise RuntimeError("Timed out waiting for torrent metadata")
                time.sleep(1)

            # Apply file selection: set priority 0 for unselected files
            torrent_info = handle.torrent_file()
            selected = job.get("selectedIndices")
            if selected is not None and len(selected) > 0:
                selected_set = set(int(i) for i in selected)
                for i in range(torrent_info.num_files()):
                    if i not in selected_set:
                        handle.file_priority(i, 0)
            else:
                # Default: only download video files
                for i in range(torrent_info.num_files()):
                    ext = Path(torrent_info.files().file_path(i)).suffix.lower()
                    if ext not in VIDEO_EXTENSIONS:
                        handle.file_priority(i, 0)

            job["totalSize"] = torrent_info.total_size()

            # Wait for download to complete, updating progress
            while True:
                if job_id not in self.active_handles:
                    return dict(job)
                s = handle.status()
                if s.is_finished:
                    break
                job["progress"] = round(s.progress * 100, 1)
                job["downloadRate"] = s.download_rate
                job["downloaded"] = s.total_done
                job["totalSize"] = s.total_wanted
                job["connections"] = s.num_peers
                if s.download_rate > 0 and s.total_wanted > s.total_done:
                    remaining = s.total_wanted - s.total_done
                    job["eta"] = int(remaining / s.download_rate)
                else:
                    job["eta"] = 0
                job["updatedAt"] = now_iso()
                time.sleep(2)

            # Snapshot priorities before removing the torrent. libtorrent invalidates
            # the handle after remove_torrent(), including file_priority() access.
            downloaded_files = [
                torrent_info.files().file_path(i)
                for i in range(torrent_info.num_files())
                if handle.file_priority(i) > 0
            ]
            job["downloadedFiles"] = downloaded_files
            self._mark_job(job, "completed")
            self.active_handles.pop(job_id, None)
            try:
                self.lt_session.remove_torrent(handle)
            except Exception:
                pass
        except Exception as error:
            if job.get("status") == "cancelled" and job_id not in self.active_handles:
                return dict(job)
            self.active_handles.pop(job_id, None)
            try:
                self.lt_session.remove_torrent(handle)
            except Exception:
                pass
            self._mark_job(job, "failed", str(error))
        finally:
            self.active_handles.pop(job_id, None)

        return dict(job)

    def pause_job(self, job_id: str) -> Dict[str, Any]:
        job = self._job_or_error(job_id)
        if job.get("status") not in ("running",):
            raise ValueError("Job is not running")
        if job["type"] == "magnet":
            handle = self.active_handles.get(job_id)
            if handle is not None:
                handle.pause()
        self._mark_job(job, "paused")
        return dict(job)

    def resume_job(self, job_id: str) -> Dict[str, Any]:
        job = self._job_or_error(job_id)
        if job.get("status") not in ("paused",):
            raise ValueError("Job is not paused")
        if job["type"] == "magnet":
            handle = self.active_handles.get(job_id)
            if handle is not None:
                handle.resume()
        self._mark_job(job, "running")
        return dict(job)

    def cancel_job(self, job_id: str) -> Dict[str, Any]:
        job = self._job_or_error(job_id)
        if job.get("status") in ("completed", "failed", "cancelled"):
            raise ValueError("Job is already finished")

        if job["type"] == "magnet":
            handle = self.active_handles.pop(job_id, None)
            if handle is not None:
                try:
                    self.lt_session.remove_torrent(handle)
                except Exception:
                    pass
        elif job["type"] == "url":
            process = self.active_processes.pop(job_id, None)
            if process is not None and process.poll() is None:
                process.terminate()

        self._mark_job(job, "cancelled")
        return dict(job)

    def remove_job(self, job_id: str) -> Dict[str, Any]:
        job = self.jobs.pop(job_id, None)
        if not job:
            raise ValueError("Job not found")
        # Clean up any active resources
        handle = self.active_handles.pop(job_id, None)
        if handle is not None:
            try:
                self.lt_session.remove_torrent(handle)
            except Exception:
                pass
        process = self.active_processes.pop(job_id, None)
        if process is not None and process.poll() is None:
            process.terminate()
        return {"removed": job_id}

    def list_jobs(self, limit: int = 50) -> Dict[str, Any]:
        # Refresh live progress from active handles
        for job_id, handle in list(self.active_handles.items()):
            job = self.jobs.get(job_id)
            if not job:
                continue
            try:
                s = handle.status()
                job["progress"] = round(s.progress * 100, 1)
                job["downloadRate"] = s.download_rate
                job["downloaded"] = s.total_done
                job["totalSize"] = s.total_wanted
                job["connections"] = s.num_peers
                if s.download_rate > 0 and s.total_wanted > s.total_done:
                    job["eta"] = int((s.total_wanted - s.total_done) / s.download_rate)
                else:
                    job["eta"] = 0
                job["updatedAt"] = now_iso()
            except Exception:
                pass

        jobs = sorted(
            self.jobs.values(), key=lambda item: item["createdAt"], reverse=True
        )
        return {"jobs": [dict(item) for item in jobs[:limit]]}

    def get_job(self, job_id: str) -> Optional[Dict[str, Any]]:
        job = self.jobs.get(job_id)
        if not job:
            return None
        # Refresh live progress if active
        handle = self.active_handles.get(job_id)
        if handle is not None:
            try:
                s = handle.status()
                job["progress"] = round(s.progress * 100, 1)
                job["downloadRate"] = s.download_rate
                job["downloaded"] = s.total_done
                job["totalSize"] = s.total_wanted
                job["connections"] = s.num_peers
                if s.download_rate > 0 and s.total_wanted > s.total_done:
                    job["eta"] = int((s.total_wanted - s.total_done) / s.download_rate)
                else:
                    job["eta"] = 0
            except Exception:
                pass
        return dict(job)

    # --- Tracker source management ---

    def _tracker_sources_path(self) -> Path:
        return self.cache_root / "tracker_sources.json"

    def _load_tracker_sources(self) -> List[Dict[str, Any]]:
        path = self._tracker_sources_path()
        if not path.exists():
            return []
        try:
            data = json.loads(path.read_text("utf-8"))
            return data.get("sources", [])
        except Exception:
            return []

    def _save_tracker_sources(self, sources: List[Dict[str, Any]]) -> None:
        path = self._tracker_sources_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"sources": sources}, ensure_ascii=False), "utf-8")

    def _merge_trackers(self, user_trackers: Optional[List[str]] = None) -> List[str]:
        """Merge global tracker sources with user-provided trackers."""
        sources = self._load_tracker_sources()
        seen: set = set()
        merged: List[str] = []
        for source in sources:
            for t in source.get("trackers", []):
                t = t.strip()
                if t and t not in seen:
                    seen.add(t)
                    merged.append(t)
        if user_trackers:
            for t in user_trackers:
                t = t.strip()
                if t and t not in seen:
                    seen.add(t)
                    merged.append(t)
        return merged

    def _fetch_tracker_list(self, url: str) -> List[str]:
        req = request.Request(url, headers={"User-Agent": "RabbitMedia/1.0"})
        with request.urlopen(req, timeout=15) as response:
            raw = response.read(512 * 1024)
        trackers: List[str] = []
        for line in raw.decode("utf-8", errors="replace").splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                trackers.append(line)
        if not trackers:
            raise ValueError("No trackers found in list")
        return trackers

    def get_tracker_sources(self) -> Dict[str, Any]:
        return {"sources": self._load_tracker_sources()}

    def add_tracker_source(self, url: str) -> Dict[str, Any]:
        value = str(url or "").strip()
        if not value.startswith("http://") and not value.startswith("https://"):
            raise ValueError("Invalid tracker list URL")
        sources = self._load_tracker_sources()
        for source in sources:
            if source["url"] == value:
                raise ValueError("Tracker source already exists")
        trackers = self._fetch_tracker_list(value)
        source = {
            "id": uuid.uuid4().hex,
            "url": value,
            "trackers": trackers,
            "error": None,
            "updatedAt": now_iso(),
        }
        sources.append(source)
        self._save_tracker_sources(sources)
        return dict(source)

    def remove_tracker_source(self, source_id: str) -> Dict[str, Any]:
        sources = self._load_tracker_sources()
        new_sources = [s for s in sources if s["id"] != source_id]
        self._save_tracker_sources(new_sources)
        return {"status": "removed"}

    def refresh_tracker_sources(self) -> List[Dict[str, Any]]:
        sources = self._load_tracker_sources()
        results: List[Dict[str, Any]] = []
        for source in sources:
            try:
                trackers = self._fetch_tracker_list(source["url"])
                source["trackers"] = trackers
                source["error"] = None
                source["updatedAt"] = now_iso()
            except Exception as error:
                source["error"] = str(error)
            results.append(dict(source))
        self._save_tracker_sources(sources)
        return results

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

    def _fetch_text(self, url: str, opener: Optional[Any] = None) -> str:
        req = request.Request(
            url,
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0 Safari/537.36"
                ),
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "zh-CN,zh;q=0.9",
            },
        )
        urlopen = opener.open if opener is not None else request.urlopen
        with urlopen(req, timeout=12) as response:
            raw = response.read(MAX_PAGE_BYTES + 1)
        if len(raw) > MAX_PAGE_BYTES:
            raise ValueError("Page is too large")
        return raw.decode("utf-8", errors="replace")

    def _download_url_to_path(self, job_id: str, url: str, target_path: Path) -> None:
        target_path.parent.mkdir(parents=True, exist_ok=True)
        job = self._job_or_error(job_id)
        req = request.Request(url, headers={"User-Agent": "RabbitMedia/1.0"})
        with request.urlopen(req, timeout=30) as response:
            headers = getattr(response, "headers", None)
            content_length = headers.get("Content-Length") if headers else None
            total = int(content_length) if content_length else 0
            if total:
                job["totalSize"] = total
            downloaded = 0
            start_time = time.monotonic()
            with target_path.open("wb") as output:
                while True:
                    chunk = response.read(1024 * 512)
                    if not chunk:
                        break
                    output.write(chunk)
                    downloaded += len(chunk)
                    job["downloaded"] = downloaded
                    if total:
                        job["progress"] = round(downloaded / total * 100, 1)
                    elapsed = time.monotonic() - start_time
                    if elapsed > 0:
                        job["downloadRate"] = int(downloaded / elapsed)
        job["progress"] = 100

    def _download_hls_to_path(self, job_id: str, url: str, target_path: Path) -> None:
        target_path.parent.mkdir(parents=True, exist_ok=True)
        args = [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-user_agent",
            "RabbitMedia/1.0",
            "-protocol_whitelist",
            "file,http,https,tcp,tls,crypto",
            "-i",
            url,
            "-c",
            "copy",
            str(target_path),
        ]
        process = subprocess.Popen(
            args,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.active_processes[job_id] = process
        job = self._job_or_error(job_id)
        try:
            stdout, stderr = process.communicate()
        finally:
            self.active_processes.pop(job_id, None)
        if process.returncode != 0:
            raise RuntimeError(
                _compact_log(stdout, stderr) or "ffmpeg HLS download failed"
            )
        if target_path.exists():
            job["totalSize"] = target_path.stat().st_size
            job["downloaded"] = job["totalSize"]
        job["progress"] = 100

    def _parse_external_video_page(self, url: str) -> List[Dict[str, str]]:
        args = _external_downloader_command(
            [
                "--dump-single-json",
                "--no-warnings",
                "--no-playlist",
                url,
            ]
        )
        try:
            completed = subprocess.run(
                args,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=45,
            )
        except FileNotFoundError:
            raise ValueError("yt-dlp is not installed")
        except subprocess.TimeoutExpired:
            raise ValueError("yt-dlp parse timed out")
        if completed.returncode != 0:
            raise ValueError(
                _compact_log(completed.stdout, completed.stderr)
                or "yt-dlp parse failed"
            )
        try:
            data = json.loads(completed.stdout)
        except Exception as error:
            raise ValueError(f"Invalid yt-dlp output: {error}")

        title = str(data.get("title") or data.get("id") or "bilibili").strip()
        extension = str(data.get("ext") or "mp4").strip().lower()
        if extension not in {ext.lstrip(".") for ext in VIDEO_EXTENSIONS}:
            extension = "mp4"
        filename = _safe_filename(f"{title}.{extension}")
        webpage_url = str(data.get("webpage_url") or data.get("original_url") or url)
        return [
            {
                "type": "url",
                "url": webpage_url,
                "name": filename,
                "downloader": EXTERNAL_PAGE_DOWNLOADER,
            }
        ]

    def _download_external_video_to_path(
        self, job_id: str, url: str, target_path: Path
    ) -> None:
        target_path.parent.mkdir(parents=True, exist_ok=True)
        args = _external_downloader_command(
            [
                "--no-playlist",
                "--merge-output-format",
                target_path.suffix.lstrip(".") or "mp4",
                "-f",
                "bv*+ba/b",
                "-o",
                str(target_path),
                url,
            ]
        )
        try:
            process = subprocess.Popen(
                args,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
        except FileNotFoundError:
            raise RuntimeError("yt-dlp is not installed")
        self.active_processes[job_id] = process
        job = self._job_or_error(job_id)
        try:
            stdout, stderr = process.communicate()
        finally:
            self.active_processes.pop(job_id, None)
        if process.returncode != 0:
            raise RuntimeError(_compact_log(stdout, stderr) or "yt-dlp download failed")
        if target_path.exists():
            job["totalSize"] = target_path.stat().st_size
            job["downloaded"] = job["totalSize"]
        job["progress"] = 100

    def _resolve_player_sources(
        self, page_url: str, html_text: str, opener: Optional[Any] = None
    ) -> List[Dict[str, str]]:
        source_endpoint = _extract_player_source_endpoint(page_url, html_text)
        if not source_endpoint:
            return []
        player_items = _extract_shift_encoded_player_items(html_text)
        candidates: List[Dict[str, str]] = []
        seen_sources = set()
        for item in player_items[:MAX_PLAYER_SOURCE_LOOKUPS]:
            sid = item.get("sid")
            if sid is None or sid in seen_sources:
                continue
            seen_sources.add(sid)
            media_url = self._fetch_player_source(
                source_endpoint, str(sid), page_url, opener
            )
            if not media_url:
                continue
            parser = _CandidateParser(page_url)
            for link in _candidate_links_from_text(media_url):
                parser._add_candidate(link)
            if not parser.candidates:
                parser._add_candidate(media_url)
            for link in _extract_json_candidate_values(media_url):
                parser._add_candidate(link)
            for candidate in parser.candidates:
                label = " ".join(
                    part
                    for part in [
                        str(item.get("source") or "").strip(),
                        str(item.get("title") or "").strip(),
                    ]
                    if part
                )
                if label:
                    candidate["name"] = f"{label}{Path(candidate['name']).suffix}"
                candidates.append(candidate)
        return candidates

    def _fetch_player_source(
        self, endpoint: str, source_id: str, referer: str, opener: Optional[Any] = None
    ) -> str:
        payload = urlencode({"id": source_id}).encode("utf-8")
        parsed = urlparse(endpoint)
        origin = (
            f"{parsed.scheme}://{parsed.netloc}"
            if parsed.scheme and parsed.netloc
            else ""
        )
        req = request.Request(
            endpoint,
            data=payload,
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0 Safari/537.36"
                ),
                "Accept": "*/*",
                "Content-Type": "application/x-www-form-urlencoded",
                "Origin": origin,
                "Referer": referer,
                "X-Requested-With": "XMLHttpRequest",
            },
            method="POST",
        )
        try:
            urlopen = opener.open if opener is not None else request.urlopen
            with urlopen(req, timeout=12) as response:
                raw = response.read(1024 * 1024)
        except Exception:
            return ""
        return raw.decode("utf-8", errors="replace").strip()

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
            "progress": 0,
            "downloadRate": 0,
            "downloaded": 0,
            "totalSize": 0,
            "eta": 0,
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
            if name.lower() not in {"href", "src", "data-src", "data-url"} or not value:
                continue
            self._add_candidate(value)

    def handle_data(self, data: str) -> None:
        for candidate in _candidate_links_from_text(data):
            self._add_candidate(candidate)

    def _add_candidate(self, value: str) -> None:
        link = value.strip()
        if not link:
            return
        if link.lower().startswith("magnet:?"):
            self.candidates.append(
                {"type": "magnet", "url": link, "name": _magnet_name(link)}
            )
            return

        for candidate in _candidate_links_from_text(link):
            if candidate != link:
                self._add_candidate(candidate)
        for candidate in _query_candidate_values(link):
            if candidate != link:
                self._add_candidate(candidate)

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


class _ViewSourceLineParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.in_line = False
        self.current: List[str] = []
        self.lines: List[str] = []

    def handle_starttag(self, tag: str, attrs: List[tuple]) -> None:
        if tag.lower() != "td":
            return
        attr_map = {str(key).lower(): str(value or "") for key, value in attrs}
        if attr_map.get("class") == "line-content":
            self.in_line = True
            self.current = []

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "td" and self.in_line:
            self.lines.append("".join(self.current))
            self.current = []
            self.in_line = False

    def handle_data(self, data: str) -> None:
        if self.in_line:
            self.current.append(data)


def _normalize_saved_view_source(value: str) -> str:
    text = str(value or "")
    if 'class="line-content"' not in text:
        return text
    parser = _ViewSourceLineParser()
    try:
        parser.feed(text)
    except Exception:
        return text
    return "\n".join(parser.lines) if parser.lines else text


def _candidate_links_from_text(value: str) -> List[str]:
    text = html.unescape(str(value or ""))
    text = text.replace("\\/", "/").replace("\\u002f", "/").replace("\\u002F", "/")
    candidates: List[str] = []

    for magnet in re.findall(r"magnet:\?[^\s\"'<>\\]+", text, re.IGNORECASE):
        candidates.append(magnet)

    media_ext = "|".join(re.escape(ext.lstrip(".")) for ext in DIRECT_VIDEO_EXTENSIONS)
    media_pattern = (
        rf"(?i)(?:https?:)?//[^\s\"'<>\\]+\.({media_ext})(?:\?[^\s\"'<>\\]*)?"
    )
    for match in re.finditer(media_pattern, text):
        candidates.append(match.group(0))

    relative_pattern = (
        rf"(?i)(?:\.\./|\.\/|/)[^\s\"'<>\\]+\.({media_ext})(?:\?[^\s\"'<>\\]*)?"
    )
    for match in re.finditer(relative_pattern, text):
        candidates.append(match.group(0))

    keyed_value_pattern = (
        r"(?i)[\"'](?:url|src|file|video|v|u)[\"']\s*[:=]\s*[\"']([^\"']+)[\"']"
    )
    for match in re.finditer(keyed_value_pattern, text):
        for decoded in _decoded_candidate_values(match.group(1)):
            candidates.append(decoded)
            if decoded != match.group(1):
                candidates.extend(_candidate_links_from_text(decoded))

    return candidates


def _decoded_candidate_values(value: str) -> List[str]:
    raw = str(value or "").strip()
    if not raw:
        return []

    values = [raw]
    unquoted = unquote(raw)
    if unquoted != raw:
        values.append(unquoted)

    for candidate in list(values):
        if len(candidate) < 12:
            continue
        padded = candidate + ("=" * (-len(candidate) % 4))
        try:
            decoded = base64.b64decode(padded, validate=False).decode(
                "utf-8", errors="ignore"
            )
        except Exception:
            continue
        if decoded and decoded not in values:
            values.append(decoded)

    return values


def _query_candidate_values(value: str) -> List[str]:
    parsed = urlparse(str(value or ""))
    pairs = parse_qsl(parsed.query, keep_blank_values=False)
    candidates: List[str] = []
    for key, raw in pairs:
        if key.lower() not in {"url", "src", "file", "video", "v", "u"}:
            continue
        candidates.extend(_decoded_candidate_values(raw))
    return candidates


def _extract_json_candidate_values(value: str) -> List[str]:
    text = str(value or "").strip()
    if not text or text[0] not in "[{":
        return []
    try:
        data = json.loads(text)
    except Exception:
        return []
    values: List[str] = []

    def walk(item: Any) -> None:
        if isinstance(item, dict):
            for key, nested in item.items():
                if str(key).lower() in {"url", "src", "file", "video", "playurl"}:
                    values.extend(_decoded_candidate_values(str(nested or "")))
                walk(nested)
        elif isinstance(item, list):
            for nested in item:
                walk(nested)
        elif isinstance(item, str):
            values.extend(_candidate_links_from_text(item))

    walk(data)
    return values


def _extract_player_source_endpoint(page_url: str, html_text: str) -> str:
    ajax_match = re.search(
        r"(?is)\$\.ajax\s*\(\s*\{.*?url\s*:\s*['\"]([^'\"]+)['\"].*?data\s*:\s*\{\s*['\"]?id['\"]?\s*:",
        html_text,
    )
    if not ajax_match:
        return ""
    return urljoin(page_url, html.unescape(ajax_match.group(1)))


def _extract_shift_encoded_player_items(html_text: str) -> List[Dict[str, Any]]:
    call_arg = _extract_function_call_argument(html_text, "var urlList = decryptDict")
    if not call_arg:
        return []
    try:
        encoded = ast.literal_eval(call_arg)
    except Exception:
        return []
    decoded = _shift_decode_value(encoded)
    if not isinstance(decoded, dict):
        return []

    sources = decoded.get("source")
    groups = decoded.get("url_list")
    if not isinstance(groups, list):
        return []
    items: List[Dict[str, Any]] = []
    for group_index, group in enumerate(groups):
        source_label = ""
        if isinstance(sources, list) and group_index < len(sources):
            source_label = str(sources[group_index] or "")
        if not isinstance(group, list):
            continue
        for item in group:
            if not isinstance(item, dict) or item.get("sid") is None:
                continue
            items.append(
                {
                    "sid": item.get("sid"),
                    "source": source_label or item.get("name") or "",
                    "title": item.get("title") or "",
                }
            )
    return items


def _extract_function_call_argument(text: str, marker: str) -> str:
    start = text.find(marker)
    if start < 0:
        return ""
    paren = text.find("(", start)
    if paren < 0:
        return ""

    depth = 0
    quote: Optional[str] = None
    escaped = False
    for index in range(paren, len(text)):
        char = text[index]
        if quote:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == quote:
                quote = None
            continue
        if char in {"'", '"'}:
            quote = char
            continue
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                return text[paren + 1 : index]
    return ""


def _shift_decode_value(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            _shift_decode_text(str(key)): _shift_decode_value(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_shift_decode_value(item) for item in value]
    if isinstance(value, str):
        decoded = _shift_decode_text(value)
        try:
            return json.loads(decoded)
        except Exception:
            return decoded
    return value


def _shift_decode_text(value: str) -> str:
    return "".join(chr(ord(char) - 1) for char in value)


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
    if Path(name).suffix.lower() not in DIRECT_VIDEO_EXTENSIONS:
        raise ValueError("Unsupported video extension")
    return name


def _download_filename(url: str, filename: Optional[str] = None) -> str:
    name = _safe_filename(filename or _filename_from_url(url))
    source_format = _url_source_format(url)
    suffix = Path(name).suffix.lower()
    if source_format == "hls":
        if suffix == ".m3u8":
            name = f"{Path(name).stem}.mp4"
        elif suffix not in VIDEO_EXTENSIONS:
            name = f"{name}.mp4"
    if Path(name).suffix.lower() not in VIDEO_EXTENSIONS:
        raise ValueError("Unsupported video extension")
    return name


def _download_filename_from_external_source(
    url: str, filename: Optional[str] = None
) -> str:
    if filename:
        name = _safe_filename(filename)
        if Path(name).suffix.lower() not in VIDEO_EXTENSIONS:
            name = f"{name}.mp4"
        if Path(name).suffix.lower() not in VIDEO_EXTENSIONS:
            raise ValueError("Unsupported video extension")
        return name

    parsed = urlparse(url)
    stem = Path(unquote(parsed.path)).stem or parsed.netloc or "video"
    return _safe_filename(f"{stem}.mp4")


def _url_source_format(url: str) -> str:
    parsed = urlparse(url)
    return "hls" if Path(unquote(parsed.path)).suffix.lower() == ".m3u8" else "file"


def _normalized_url_downloader(value: Optional[str]) -> Optional[str]:
    downloader = str(value or "").strip().lower()
    if not downloader:
        return None
    if downloader != EXTERNAL_PAGE_DOWNLOADER:
        raise ValueError("Unsupported URL downloader")
    return downloader


def _is_bilibili_url(url: str) -> bool:
    host = urlparse(url).netloc.lower()
    return host == "bilibili.com" or host.endswith(".bilibili.com") or host == "b23.tv"


def _external_downloader_command(args: List[str]) -> List[str]:
    executable = shutil.which(EXTERNAL_PAGE_DOWNLOADER)
    if executable:
        return [executable, *args]
    if importlib.util.find_spec("yt_dlp") is not None:
        return [sys.executable, "-m", "yt_dlp", *args]
    return [EXTERNAL_PAGE_DOWNLOADER, *args]


def _validated_magnet_link(value: str) -> str:
    link = str(value or "").strip()
    lower = link.lower()
    if not lower.startswith("magnet:?") or "xt=urn:btih:" not in lower:
        raise ValueError("Invalid magnet link")
    return link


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
