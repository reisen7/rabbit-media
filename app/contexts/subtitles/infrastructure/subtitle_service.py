import asyncio
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from app.contexts.subtitles.infrastructure.auto_ai_subtitle_runner import run_auto_ai_subtitle_job
from app.support.utils import get_nested, normalize_string_list, now_iso, parse_int, redact_local_paths, sha1_text


# Read allowed subtitle languages from config.
def resolve_subtitle_languages(config: Dict[str, Any]) -> Set[str]:
    raw = get_nested(config, ["subtitles", "languages"], None)
    if raw is None:
        return {"auto"}

    languages = set(normalize_string_list(raw))
    if not languages:
        return {"auto"}
    languages.add("auto")
    return languages


# Resolve the device used by Whisper from subtitle and whisper config.
def resolve_subtitle_device(config: Dict[str, Any]) -> str:
    explicit_device = get_nested(config, ["subtitles", "device"], None)
    if explicit_device not in (None, ""):
        return str(explicit_device)

    whisper_gpu = get_nested(config, ["whisper", "gpu"], False)
    if not bool(whisper_gpu):
        return "cpu"

    whisper_device = get_nested(config, ["whisper", "device"], 0)
    if isinstance(whisper_device, int):
        return f"cuda:{whisper_device}"

    device_text = str(whisper_device or "0").strip()
    if device_text.isdigit():
        return f"cuda:{device_text}"
    if device_text.lower().startswith("cuda"):
        return device_text
    return "cuda:0"


# Parse an SRT timestamp into seconds.
def parse_srt_timestamp(value: str) -> Optional[float]:
    match = re.match(r"^(\d{2}):(\d{2}):(\d{2})[,.](\d{3})$", value.strip())
    if not match:
        return None
    hours, minutes, seconds, millis = [int(part) for part in match.groups()]
    return hours * 3600 + minutes * 60 + seconds + millis / 1000


# Parse SRT text into frontend-friendly cue objects.
def parse_srt_cues(text: str) -> List[Dict[str, Any]]:
    cues: List[Dict[str, Any]] = []
    blocks = re.split(r"\r?\n\s*\r?\n", text.strip())
    for index, block in enumerate(blocks):
        lines = [line.strip("\ufeff") for line in block.splitlines() if line.strip()]
        if not lines:
            continue
        if re.match(r"^\d+$", lines[0]) and len(lines) > 1:
            lines = lines[1:]
        if not lines or "-->" not in lines[0]:
            continue
        start_raw, end_raw = [part.strip().split(" ")[0] for part in lines[0].split("-->", 1)]
        start = parse_srt_timestamp(start_raw)
        end = parse_srt_timestamp(end_raw)
        if start is None or end is None or end <= start:
            continue
        cue_text = "\n".join(lines[1:]).strip()
        if not cue_text:
            continue
        cues.append(
            {
                "id": f"{index + 1}-{start:.3f}-{end:.3f}",
                "start": start,
                "end": end,
                "text": cue_text,
            }
        )
    return cues


# Manages subtitle cache state and embedded generation jobs.
class SubtitleService:
    # Store subtitle config, cache paths, and active job state.
    def __init__(
        self,
        root_dir: Path,
        config: Dict[str, Any],
        cache_dir: Path,
        redaction_roots: Optional[List[Path]] = None,
    ) -> None:
        self.root_dir = root_dir
        self.config = config
        self.cache_dir = cache_dir
        self.redaction_roots = redaction_roots or [root_dir]
        self.jobs: Dict[str, Dict[str, Any]] = {}
        self.errors: Dict[str, str] = {}
        self.lock: Optional[asyncio.Lock] = None
        self.lock_loop: Optional[asyncio.AbstractEventLoop] = None
        self.allowed_languages = resolve_subtitle_languages(config)
        self.target_language = str(get_nested(config, ["subtitles", "targetLanguage"], "zh"))
        self.default_language = str(get_nested(config, ["subtitles", "language"], "auto"))
        self.translate_threads = max(1, parse_int(get_nested(config, ["subtitles", "translateThreads"], 6), 6))
        self.device = resolve_subtitle_device(config)
        self.hf_model_path = str(get_nested(config, ["subtitles", "hfModelPath"], ""))
        self.language_hints = get_nested(config, ["subtitles", "languageHints"], {})

    # Ensure subtitle cache and job directories exist.
    async def ensure_cache_dir(self) -> None:
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        (self.cache_dir / "jobs").mkdir(parents=True, exist_ok=True)

    # Return the event-loop-local lock for subtitle job tracking.
    def _get_lock(self) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        if self.lock is None or self.lock_loop is not loop:
            self.lock = asyncio.Lock()
            self.lock_loop = loop
        return self.lock

    # Normalize a requested subtitle language against configured choices.
    def normalize_language(self, language: Optional[str]) -> str:
        value = str(language or self.default_language or "auto")
        return value if value in self.allowed_languages else "auto"

    # Infer source language from configured filename hints when auto is requested.
    def infer_language(self, relative_path: str, requested_language: str) -> str:
        if requested_language != "auto":
            return requested_language

        text = relative_path.lower()
        if isinstance(self.language_hints, dict):
            for language, hints in self.language_hints.items():
                if language in {"ko", "ja", "zh", "en"} and isinstance(hints, list):
                    for hint in hints:
                        if str(hint).lower() in text:
                            return language
        return "en"

    # Build a stable subtitle cache key for one video and language.
    def cache_key(self, item: Dict[str, Any], language: str) -> str:
        return sha1_text(f"{item['relativePath']}|{item['modifiedAt']}|{language}|auto-ai-subtitle-v1")

    # Return all cache paths used by one subtitle job.
    def cache_paths(self, item: Dict[str, Any], language: str) -> Dict[str, Path]:
        key = self.cache_key(item, language)
        return {
            "key": self.cache_dir / key,
            "raw": self.cache_dir / f"{key}.raw.srt",
            "translated": self.cache_dir / f"{key}.zh.srt",
            "details": self.cache_dir / f"{key}.json",
            "job_dir": self.cache_dir / "jobs" / key,
        }

    # Return current subtitle cache or job state for a video.
    async def get_state(self, source: Dict[str, Any], language: Optional[str]) -> Dict[str, Any]:
        await self.ensure_cache_dir()
        requested_language = self.normalize_language(language)
        paths = self.cache_paths(source["indexedVideo"], requested_language)
        key = paths["key"].name
        job = self.jobs.get(key)

        translated = paths["translated"].exists() and paths["translated"].stat().st_size > 0
        raw = paths["raw"].exists() and paths["raw"].stat().st_size > 0
        if translated or raw:
            srt_path = paths["translated"] if translated else paths["raw"]
            return {
                "status": "ready",
                "source": "embedded_auto_ai_subtitle",
                "active": bool(job),
                "startedAt": job.get("startedAt") if job else None,
                "details": "",
                "translated": translated,
                "subtitleLanguage": requested_language,
                "targetLanguage": self.target_language if translated else None,
                "cues": parse_srt_cues(srt_path.read_text(encoding="utf-8", errors="ignore")),
            }

        if job:
            return {
                "status": "processing",
                "source": "embedded_auto_ai_subtitle",
                "active": True,
                "startedAt": job.get("startedAt"),
                "details": job.get("details", ""),
                "translated": False,
                "subtitleLanguage": requested_language,
                "targetLanguage": self.target_language,
                "cues": [],
            }

        error = self.errors.get(key)
        if error:
            return {
                "status": "error",
                "source": "embedded_auto_ai_subtitle",
                "active": False,
                "startedAt": None,
                "details": error,
                "translated": False,
                "subtitleLanguage": requested_language,
                "targetLanguage": self.target_language,
                "cues": [],
            }

        return {
            "status": "missing",
            "source": "embedded_auto_ai_subtitle",
            "active": False,
            "startedAt": None,
            "details": "",
            "translated": False,
            "subtitleLanguage": requested_language,
            "targetLanguage": self.target_language,
            "cues": [],
        }

    # Start subtitle generation when cache is missing or refresh is forced.
    async def prepare(self, source: Dict[str, Any], language: Optional[str], force: bool = False) -> Dict[str, Any]:
        await self.ensure_cache_dir()
        requested_language = self.normalize_language(language)
        paths = self.cache_paths(source["indexedVideo"], requested_language)
        key = paths["key"].name

        if not force:
            state = await self.get_state(source, requested_language)
            if state["status"] == "ready":
                return state
            if state["status"] == "processing":
                return state

        async with self._get_lock():
            if key in self.jobs:
                return await self.get_state(source, requested_language)
            self.errors.pop(key, None)
            job = {
                "startedAt": now_iso(),
                "details": "",
                "task": None,
            }
            task = asyncio.create_task(self._run_job(source, requested_language, paths, job))
            job["task"] = task
            self.jobs[key] = job

        return await self.get_state(source, requested_language)

    # Execute one subtitle job and record user-facing errors.
    async def _run_job(
        self,
        source: Dict[str, Any],
        requested_language: str,
        paths: Dict[str, Path],
        job: Dict[str, Any],
    ) -> None:
        key = paths["key"].name
        try:
            await asyncio.to_thread(self._run_tool_job, source, requested_language, paths, job)
        except Exception as error:
            self.errors[key] = redact_local_paths(str(error), self.redaction_roots)
        finally:
            self.jobs.pop(key, None)

    # Run the embedded auto_ai_subtitle pipeline and publish generated files.
    def _run_tool_job(
        self,
        source: Dict[str, Any],
        requested_language: str,
        paths: Dict[str, Path],
        job: Dict[str, Any],
    ) -> None:
        paths["job_dir"].mkdir(parents=True, exist_ok=True)
        effective_language = self.infer_language(source["indexedVideo"]["relativePath"], requested_language)
        audio_path = paths["job_dir"] / "audio.mp3"
        raw_path = paths["job_dir"] / "raw.srt"
        translated_path = paths["job_dir"] / "translated.srt"

        job["details"] = "running embedded auto_ai_subtitle"
        run_auto_ai_subtitle_job(
            input_path=source["absolutePath"],
            audio_path=audio_path,
            raw_srt_path=raw_path,
            translated_srt_path=translated_path,
            source_language=effective_language,
            target_language=self.target_language,
            translate_threads=self.translate_threads,
            hf_model_path=self.hf_model_path,
            device=self.device,
            progress=lambda detail: job.update({"details": detail}),
        )

        if translated_path.exists() and translated_path.stat().st_size > 0:
            translated_path.replace(paths["translated"])
        if raw_path.exists() and raw_path.stat().st_size > 0:
            raw_path.replace(paths["raw"])

        if not paths["raw"].exists() and not paths["translated"].exists():
            raise RuntimeError("embedded auto_ai_subtitle did not create subtitle output")
