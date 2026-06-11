import asyncio
import base64
import json
import re
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Set, Tuple

from app.contexts.video_catalog.application.tagging import build_video_tags
from app.support.media_types import finite_number_or_none, normalize_probe_info
from app.support.utils import (
    now_iso,
    read_json_file,
    run_subprocess,
    sha1_text,
    write_json_file,
)


class AiTaggingMixin:
    # Build the stable cache key used for one video's AI tag result.
    def ai_tag_cache_key(self, item: Dict[str, Any]) -> str:
        return sha1_text(f"{item['relativePath']}|{item['modifiedAt']}|ai-tags-v1")

    # Return all cache paths used by one AI tag job.
    def ai_tag_cache_paths(self, item: Dict[str, Any]) -> Dict[str, Path]:
        key = self.ai_tag_cache_key(item)
        return {
            "key": self.ai_tag_cache_dir / key,
            "details": self.ai_tag_cache_dir / f"{key}.json",
            "frames": self.ai_tag_cache_dir / "frames" / key,
        }

    # Return cached AI tag state for one indexed video.
    def ai_tag_state(self, source: Dict[str, Any]) -> Dict[str, Any]:
        paths = self.ai_tag_cache_paths(source["indexedVideo"])
        key = paths["key"].name
        path = paths["details"]
        if path.exists():
            raw = read_json_file(path, {})
            tags = raw.get("tags") if isinstance(raw, dict) else []
            return {
                "status": "ready",
                "active": False,
                "tags": tags if isinstance(tags, list) else [],
                "source": (
                    raw.get("source", "cache") if isinstance(raw, dict) else "cache"
                ),
                "details": raw.get("details", "") if isinstance(raw, dict) else "",
                "summary": raw.get("summary", "") if isinstance(raw, dict) else "",
                "generatedAt": (
                    raw.get("generatedAt") if isinstance(raw, dict) else None
                ),
                "model": raw.get("model") if isinstance(raw, dict) else None,
                "frameCount": raw.get("frameCount", 0) if isinstance(raw, dict) else 0,
            }

        job = self.ai_tag_jobs.get(key)
        if job:
            return {
                "status": "processing",
                "active": True,
                "tags": [],
                "source": "ollama",
                "startedAt": job.get("startedAt"),
                "details": job.get("details", "AI tag job is running"),
            }

        error = self.ai_tag_errors.get(key)
        if error:
            return {
                "status": "error",
                "active": False,
                "tags": [],
                "source": "ollama",
                "details": error,
            }

        return {
            "status": "missing",
            "active": False,
            "tags": [],
            "details": "",
        }

    # Start AI tag generation when cache is missing or refresh is forced.
    async def prepare_ai_tags(
        self, source: Dict[str, Any], force: bool = False
    ) -> Dict[str, Any]:
        self.ai_tag_cache_dir.mkdir(parents=True, exist_ok=True)
        paths = self.ai_tag_cache_paths(source["indexedVideo"])
        key = paths["key"].name

        if not force:
            state = self.ai_tag_state(source)
            if state["status"] in {"ready", "processing"}:
                return state

        async with self._get_ai_tag_lock():
            if key in self.ai_tag_jobs:
                return self.ai_tag_state(source)
            self.ai_tag_errors.pop(key, None)
            job = {
                "startedAt": now_iso(),
                "details": "starting AI tag job",
                "task": None,
            }
            task = asyncio.create_task(self._run_ai_tag_job(source, paths, job))
            job["task"] = task
            self.ai_tag_jobs[key] = job

        return self.ai_tag_state(source)

    # Execute one AI tag job and record user-facing errors.
    async def _run_ai_tag_job(
        self, source: Dict[str, Any], paths: Dict[str, Path], job: Dict[str, Any]
    ) -> None:
        key = paths["key"].name
        try:
            await asyncio.to_thread(self._run_ai_tag_job_sync, source, paths, job)
        except Exception as error:
            self.ai_tag_errors[key] = self.redact_local_path(str(error))
        finally:
            self.ai_tag_jobs.pop(key, None)

    # Generate AI tags through Ollama when configured, falling back to indexed metadata tags.
    def _run_ai_tag_job_sync(
        self, source: Dict[str, Any], paths: Dict[str, Path], job: Dict[str, Any]
    ) -> None:
        item = source["indexedVideo"]
        paths["details"].parent.mkdir(parents=True, exist_ok=True)
        media_info = normalize_probe_info(
            self.codec_cache.get(f"{item['relativePath']}:{item['modifiedAt']}")
        )
        if not media_info["probed"] or not media_info["detailsProbed"]:
            media_info = self._probe_media_info_sync(source["absolutePath"])
            self.codec_cache[f"{item['relativePath']}:{item['modifiedAt']}"] = (
                media_info
            )
            self._save_codec_cache()

        metadata_tags = build_video_tags(item, media_info, self.tag_keywords)
        model = self.app_config.ai_tags.model
        ollama_url = self.app_config.ollama.url
        tags = list(metadata_tags)
        details = ""
        summary = ""
        source_name = "metadata"
        frame_count = 0

        if model and ollama_url:
            try:
                job["details"] = "extracting video frames"
                frames = self._extract_ai_tag_frames(
                    source["absolutePath"], paths["frames"], media_info
                )
                frame_count = len(frames)
                if frames:
                    job["details"] = "requesting Ollama vision model"
                    generated_tags, summary = self._generate_ollama_ai_tags(
                        item, frames, model, ollama_url
                    )
                    tags = self._merge_tag_lists(
                        generated_tags, metadata_tags, limit=32
                    )
                    source_name = "ollama"
                else:
                    details = "No frames were extracted; metadata tags were used."
                    source_name = "metadata-fallback"
            except Exception as error:
                details = self.redact_local_path(str(error))
                source_name = "metadata-fallback"

        if not tags:
            tags = [item["extension"].replace(".", "").upper()]

        write_json_file(
            paths["details"],
            {
                "relativePath": item["relativePath"],
                "status": "ready",
                "source": source_name,
                "model": model or None,
                "tags": tags,
                "summary": summary,
                "details": details,
                "metadataTags": metadata_tags,
                "frameCount": frame_count,
                "generatedAt": now_iso(),
            },
        )
        job["details"] = "AI tag cache ready"

    # Extract representative frames for an Ollama vision tag request.
    def _extract_ai_tag_frames(
        self, input_path: Path, frame_dir: Path, media_info: Dict[str, Any]
    ) -> List[Path]:
        frame_dir.mkdir(parents=True, exist_ok=True)
        for item in frame_dir.iterdir():
            if item.is_file():
                item.unlink()

        interval = self.app_config.ai_tags.frame_interval_seconds
        max_frames = self.app_config.ai_tags.max_frames
        image_max_width = self.app_config.ai_tags.image_max_width
        duration = finite_number_or_none(media_info.get("duration")) or 0
        start_ratio = self.app_config.ai_tags.sample_start_ratio
        end_ratio = self.app_config.ai_tags.sample_end_ratio
        output_pattern = frame_dir / "frame-%04d.jpg"

        args = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y"]
        if duration > 5:
            start_seconds = max(0.0, duration * start_ratio)
            span_seconds = max(1.0, duration * end_ratio - start_seconds)
            args.extend(["-ss", f"{start_seconds:.3f}"])
            args.extend(["-i", str(input_path), "-t", f"{span_seconds:.3f}"])
        else:
            args.extend(["-i", str(input_path)])
        args.extend(
            [
                "-vf",
                f"fps=1/{interval},scale='min({image_max_width},iw)':-2",
                "-frames:v",
                str(max_frames),
                "-q:v",
                "5",
                str(output_pattern),
            ]
        )

        result = run_subprocess(args, timeout=max(30, max_frames * 5))
        if result.returncode != 0:
            raise RuntimeError(
                result.stderr.strip() or "ffmpeg frame extraction failed"
            )
        return sorted(
            path
            for path in frame_dir.glob("frame-*.jpg")
            if path.is_file() and path.stat().st_size > 0
        )

    # Request Chinese library tags from an Ollama vision model.
    def _generate_ollama_ai_tags(
        self,
        item: Dict[str, Any],
        frames: List[Path],
        model: str,
        ollama_url: str,
    ) -> Tuple[List[str], str]:
        batch_size = self.app_config.ai_tags.batch_size
        timeout_ms = self.app_config.ai_tags.request_timeout_ms
        timeout_seconds = timeout_ms / 1000
        tags: List[str] = []
        summaries: List[str] = []

        for start in range(0, len(frames), batch_size):
            batch = frames[start : start + batch_size]
            images = [
                base64.b64encode(path.read_bytes()).decode("ascii") for path in batch
            ]
            prompt = (
                "请根据这些视频截图和文件名生成适合本地视频库搜索的中文标签。"
                '只返回 JSON，格式为 {"tags":["标签1","标签2"],"summary":"一句话概括"}。'
                "标签控制在 4 到 12 个，优先描述题材、场景、语言、画幅、画质和可检索特征，避免猜测人物身份。"
                f"\n文件名：{item['relativePath']}"
            )
            response_text = self._call_ollama_generate(
                ollama_url, model, prompt, images, timeout_seconds
            )
            parsed_tags, summary = self._parse_ai_tag_response(response_text)
            tags = self._merge_tag_lists(tags, parsed_tags, limit=32)
            if summary:
                summaries.append(summary)

        return tags, "；".join(summaries[:3])

    # Call Ollama's generate API with optional base64 image payloads.
    def _call_ollama_generate(
        self,
        ollama_url: str,
        model: str,
        prompt: str,
        images: List[str],
        timeout_seconds: float,
    ) -> str:
        payload = {
            "model": model,
            "prompt": prompt,
            "images": images,
            "stream": False,
            "options": {"temperature": 0.1},
        }
        request = urllib.request.Request(
            f"{ollama_url.rstrip('/')}/api/generate",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout_seconds) as response:
                body = response.read().decode("utf-8", errors="ignore")
        except urllib.error.URLError as error:
            raise RuntimeError(f"Ollama request failed: {error}") from error
        parsed = json.loads(body or "{}")
        return str(parsed.get("response") or "")

    # Parse a model response into normalized tag strings and a short summary.
    def _parse_ai_tag_response(self, response_text: str) -> Tuple[List[str], str]:
        text = response_text.strip()
        payload: Any = None
        try:
            payload = json.loads(text)
        except json.JSONDecodeError:
            match = re.search(r"\{.*\}", text, flags=re.S)
            if match:
                try:
                    payload = json.loads(match.group(0))
                except json.JSONDecodeError:
                    payload = None

        if isinstance(payload, dict):
            raw_tags = payload.get("tags", [])
            summary = str(payload.get("summary") or "").strip()
        else:
            raw_tags = re.split(r"[\n,，、;；]+", text)
            summary = ""
        return self._normalize_ai_tags(raw_tags), summary

    # Normalize generated tags for cache storage and frontend display.
    def _normalize_ai_tags(self, raw_tags: Any) -> List[str]:
        tags: List[str] = []
        seen: Set[str] = set()
        candidates = raw_tags if isinstance(raw_tags, list) else []
        for item in candidates:
            tag = (
                re.sub(r"^[\s\-*#\d.]+", "", str(item or ""))
                .strip()
                .strip("\"'`[]【】")
            )
            if 1 < len(tag) <= 24 and tag not in seen:
                seen.add(tag)
                tags.append(tag)
            if len(tags) >= 32:
                break
        return tags

    # Merge tag lists while preserving order and uniqueness.
    def _merge_tag_lists(self, *tag_lists: List[str], limit: int = 32) -> List[str]:
        tags: List[str] = []
        seen: Set[str] = set()
        for tag_list in tag_lists:
            for tag in tag_list:
                value = str(tag or "").strip()
                if value and value not in seen:
                    seen.add(value)
                    tags.append(value)
                if len(tags) >= limit:
                    return tags
        return tags

    # Coerce one config value to a bounded float.
    def _clamp_float(
        self, value: Any, minimum: float, maximum: float, fallback: float
    ) -> float:
        try:
            number = float(value)
        except (TypeError, ValueError):
            return fallback
        return max(minimum, min(maximum, number))
