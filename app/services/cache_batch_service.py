import asyncio
from typing import Any, Dict, List, Optional

from app.support.utils import create_bulk_job_status, now_iso


class CacheBatchMixin:
    # Return a JSON-safe copy of a cache batch job status.
    def cache_job_status(self, job_key: str) -> Dict[str, Any]:
        return dict(self.cache_jobs[job_key])

    # Append one bounded log line to a cache batch job.
    def _append_cache_job_log(self, job: Dict[str, Any], message: str) -> None:
        logs = list(job.get("logs") or [])
        logs.append(f"{now_iso()} {message}")
        job["logs"] = logs[-80:]

    # Reset one batch cache job to a running status.
    def _start_cache_job_status(
        self,
        job_key: str,
        total: int,
        scope: str,
        force: bool,
        language: Optional[str] = None,
    ) -> Dict[str, Any]:
        job = create_bulk_job_status(str(self.cache_jobs[job_key]["cache"]))
        job.update(
            {
                "status": "running",
                "running": True,
                "total": total,
                "queued": total,
                "scope": scope or "all",
                "force": force,
                "language": language,
                "startedAt": now_iso(),
                "finishedAt": None,
            }
        )
        self.cache_jobs[job_key] = job
        self.cache_job_stop_requests[job_key] = False
        return job

    # Request a running cache batch job to stop after the current item.
    def stop_cache_job(self, job_key: str) -> Dict[str, Any]:
        job = self.cache_jobs[job_key]
        if not job.get("running"):
            return self.cache_job_status(job_key)
        self.cache_job_stop_requests[job_key] = True
        job["status"] = "stopping"
        self._append_cache_job_log(job, "stop requested")
        return self.cache_job_status(job_key)

    # Start a scoped AI tag batch cache job.
    async def start_ai_tag_cache_job(self, videos: List[Dict[str, Any]], force: bool = False, scope: str = "") -> Dict[str, Any]:
        return self._start_cache_batch_job("aiTags", videos, force, scope, None, self._run_ai_tag_cache_batch)

    # Start a scoped subtitle batch cache job.
    async def start_subtitle_cache_job(
        self,
        videos: List[Dict[str, Any]],
        force: bool = False,
        scope: str = "",
        language: Optional[str] = None,
    ) -> Dict[str, Any]:
        normalized_language = self.subtitle_service.normalize_language(language)
        return self._start_cache_batch_job(
            "subtitles",
            videos,
            force,
            scope,
            normalized_language,
            self._run_subtitle_cache_batch,
        )

    # Create one background batch task unless the same cache job is already active.
    def _start_cache_batch_job(
        self,
        job_key: str,
        videos: List[Dict[str, Any]],
        force: bool,
        scope: str,
        language: Optional[str],
        runner: Any,
    ) -> Dict[str, Any]:
        current_task = self.cache_job_tasks.get(job_key)
        if current_task and not current_task.done():
            return self.cache_job_status(job_key)

        job = self._start_cache_job_status(job_key, len(videos), scope, force, language)
        task = asyncio.create_task(runner(videos, force, scope, language))
        self.cache_job_tasks[job_key] = task
        self._append_cache_job_log(job, f"started {len(videos)} item(s)")
        return self.cache_job_status(job_key)

    # Run an AI tag cache batch sequentially.
    async def _run_ai_tag_cache_batch(
        self,
        videos: List[Dict[str, Any]],
        force: bool,
        _scope: str,
        _language: Optional[str],
    ) -> None:
        await self._run_cache_batch("aiTags", videos, force, None, self._prepare_and_wait_ai_tags)

    # Run a subtitle cache batch sequentially.
    async def _run_subtitle_cache_batch(
        self,
        videos: List[Dict[str, Any]],
        force: bool,
        _scope: str,
        language: Optional[str],
    ) -> None:
        await self._run_cache_batch("subtitles", videos, force, language, self._prepare_and_wait_subtitles)

    # Process one batch cache job and keep public status counters up to date.
    async def _run_cache_batch(
        self,
        job_key: str,
        videos: List[Dict[str, Any]],
        force: bool,
        language: Optional[str],
        prepare_one: Any,
    ) -> None:
        job = self.cache_jobs[job_key]
        try:
            for index, item in enumerate(videos, 1):
                if self.cache_job_stop_requests.get(job_key):
                    job["status"] = "stopped"
                    self._append_cache_job_log(job, "stopped")
                    return

                relative_path = item["relativePath"]
                job["currentIndex"] = index
                job["currentFile"] = relative_path
                job["queued"] = max(0, int(job.get("total") or 0) - index)
                source = await self.stat_indexed_video(relative_path)
                if not source:
                    job["failed"] += 1
                    job["lastError"] = f"{relative_path}: video not found"
                    self._append_cache_job_log(job, f"failed {relative_path}: video not found")
                    continue

                try:
                    state = await prepare_one(source, language, force)
                    if state["status"] == "ready":
                        if state.get("skipped"):
                            job["skipped"] += 1
                        job["ready"] += 1
                        self._append_cache_job_log(job, f"ready {relative_path}")
                    else:
                        job["failed"] += 1
                        job["lastError"] = f"{relative_path}: {state.get('details') or state['status']}"
                        self._append_cache_job_log(job, f"failed {relative_path}: {state.get('details') or state['status']}")
                except Exception as error:
                    job["failed"] += 1
                    redacted_error = self.redact_local_path(str(error))
                    job["lastError"] = f"{relative_path}: {redacted_error}"
                    self._append_cache_job_log(job, f"failed {relative_path}: {redacted_error}")
            job["status"] = "completed"
        except asyncio.CancelledError:
            job["status"] = "stopped"
            self._append_cache_job_log(job, "cancelled")
            raise
        finally:
            job["running"] = False
            job["finishedAt"] = now_iso()
            job["currentFile"] = None
            self.cache_job_stop_requests[job_key] = False
            task = self.cache_job_tasks.get(job_key)
            if task and task.done():
                self.cache_job_tasks.pop(job_key, None)

    # Prepare one AI tag cache and wait for its final state.
    async def _prepare_and_wait_ai_tags(
        self,
        source: Dict[str, Any],
        _language: Optional[str],
        force: bool,
    ) -> Dict[str, Any]:
        if not force:
            state = self.ai_tag_state(source)
            if state["status"] == "ready":
                return {**state, "skipped": True}
        await self.prepare_ai_tags(source, force=force)
        return await self._wait_for_ai_tag_state(source)

    # Prepare one subtitle cache and wait for its final state.
    async def _prepare_and_wait_subtitles(
        self,
        source: Dict[str, Any],
        language: Optional[str],
        force: bool,
    ) -> Dict[str, Any]:
        if not force:
            state = await self.subtitle_service.get_state(source, language)
            if state["status"] == "ready":
                return {**state, "skipped": True}
        await self.subtitle_service.prepare(source, language, force=force)
        return await self._wait_for_subtitle_state(source, language)

    # Poll one AI tag job until it becomes ready or fails.
    async def _wait_for_ai_tag_state(self, source: Dict[str, Any]) -> Dict[str, Any]:
        while True:
            state = self.ai_tag_state(source)
            if state["status"] in {"ready", "error"}:
                return state
            await asyncio.sleep(0.5)

    # Poll one subtitle job until it becomes ready or fails.
    async def _wait_for_subtitle_state(self, source: Dict[str, Any], language: Optional[str]) -> Dict[str, Any]:
        while True:
            state = await self.subtitle_service.get_state(source, language)
            if state["status"] in {"ready", "error"}:
                return state
            await asyncio.sleep(0.5)
