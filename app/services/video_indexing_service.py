import asyncio
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.support.media_types import EXCLUDED_DIRS, VIDEO_EXTENSIONS
from app.support.utils import (
    normalize_relative_path,
    now_iso,
    read_json_file,
    resolve_safe_path,
    utc_iso_from_timestamp,
    write_json_file,
)


class VideoIndexingMixin:
    # Load the persisted video index and discard entries outside current rules.
    def _load_index(self) -> List[Dict[str, Any]]:
        raw = read_json_file(self.index_file, [])
        if not isinstance(raw, list):
            return []
        return [item for item in raw if self._is_video_item_allowed(item)]

    # Persist the in-memory video index to the configured cache file.
    def _save_index(self) -> None:
        write_json_file(self.index_file, self.video_index)

    # Rebuild the fast lookup map by relative video path.
    def _refresh_lookup(self) -> None:
        self.video_index_by_path = {
            item["relativePath"]: item for item in self.video_index
        }

    # Validate one persisted index item against current file and cache rules.
    def _is_video_item_allowed(self, item: Any) -> bool:
        if not isinstance(item, dict) or not isinstance(item.get("relativePath"), str):
            return False
        relative_path = item["relativePath"]
        parts = relative_path.replace("\\", "/").split("/")
        if any(part in EXCLUDED_DIRS for part in parts):
            return False
        absolute_path = resolve_safe_path(self.assets_root, relative_path)
        if not absolute_path or not absolute_path.is_file():
            return False
        if self._is_inside_cache_root(absolute_path):
            return False
        ext = str(item.get("extension") or Path(relative_path).suffix).lower()
        return ext in VIDEO_EXTENSIONS

    # Check whether a path belongs to the configured cache root.
    def _is_inside_cache_root(self, path_value: Path) -> bool:
        try:
            path_value.resolve().relative_to(self.cache_root)
            return True
        except ValueError:
            return False

    # Rescan the library and persist a fresh index.
    async def rebuild_video_index(self, reason: str = "manual") -> List[Dict[str, Any]]:
        self.index_status = {
            **self.index_status,
            "building": True,
            "lastReason": reason,
            "lastError": None,
        }
        try:
            self.video_index = await asyncio.to_thread(self._scan_video_files)
            self._refresh_lookup()
            await asyncio.to_thread(self._save_index)
            self.index_status = {
                "building": False,
                "lastBuiltAt": now_iso(),
                "lastReason": reason,
                "lastError": None,
            }
            return self.video_index
        except Exception as error:
            self.index_status = {
                **self.index_status,
                "building": False,
                "lastError": str(error),
            }
            raise

    # Walk the root directory and collect video files outside excluded paths.
    def _scan_video_files(self) -> List[Dict[str, Any]]:
        files: List[Dict[str, Any]] = []
        for current_root, dir_names, file_names in os.walk(self.assets_root):
            dir_names[:] = [
                name
                for name in dir_names
                if name not in EXCLUDED_DIRS
                and not self._is_inside_cache_root(Path(current_root) / name)
            ]
            for file_name in file_names:
                full_path = Path(current_root) / file_name
                ext = full_path.suffix.lower()
                if ext not in VIDEO_EXTENSIONS:
                    continue
                try:
                    stat = full_path.stat()
                except OSError:
                    continue
                relative_path = full_path.relative_to(self.assets_root).as_posix()
                files.append(
                    {
                        "name": file_name,
                        "relativePath": relative_path,
                        "size": stat.st_size,
                        "modifiedAt": utc_iso_from_timestamp(stat.st_mtime),
                        "extension": ext,
                    }
                )
        files.sort(key=lambda item: item["relativePath"].lower())
        return files

    # Return an indexed video by its normalized relative path.
    def get_indexed_video(self, relative_path: str) -> Optional[Dict[str, Any]]:
        return self.video_index_by_path.get(normalize_relative_path(relative_path))

    # Resolve a cache request target to exact indexed videos or a directory prefix.
    def resolve_cache_targets(self, relative_path: str) -> Dict[str, Any]:
        normalized = normalize_relative_path(relative_path).strip()
        if normalized in {"", "."}:
            return {"scope": "", "exact": False, "videos": list(self.video_index)}
        if Path(normalized).is_absolute() or any(
            part == ".." for part in normalized.split("/")
        ):
            return {"scope": normalized, "exact": False, "videos": []}

        exact = self.get_indexed_video(normalized)
        if exact:
            return {"scope": normalized, "exact": True, "videos": [exact]}

        prefix = normalized.rstrip("/") + "/"
        videos = [
            item for item in self.video_index if item["relativePath"].startswith(prefix)
        ]
        return {"scope": normalized, "exact": False, "videos": videos}

    # Resolve an indexed video to its current filesystem stat and absolute path.
    async def stat_indexed_video(self, relative_path: str) -> Optional[Dict[str, Any]]:
        item = self.get_indexed_video(relative_path)
        if not item:
            return None
        absolute_path = resolve_safe_path(self.assets_root, item["relativePath"])
        if not absolute_path:
            return None
        try:
            stat = absolute_path.stat()
        except OSError:
            return None
        if not absolute_path.is_file():
            return None
        return {
            "indexedVideo": item,
            "absolutePath": absolute_path,
            "stat": stat,
            "modifiedAtIso": utc_iso_from_timestamp(stat.st_mtime),
        }

    # Rename an indexed video entry and persist the change.
    async def rename_indexed_video(
        self, relative_path: str, new_name: str
    ) -> Optional[Dict[str, Any]]:
        item = self.get_indexed_video(relative_path)
        if not item:
            return None
        item["name"] = new_name
        await asyncio.to_thread(self._save_index)
        return dict(item)

    # Remove exact indexed videos and persist the changed index.
    async def remove_indexed_videos(
        self, relative_paths: List[str], reason: str = "admin-delete"
    ) -> Dict[str, Any]:
        targets = {
            normalize_relative_path(path)
            for path in relative_paths
            if isinstance(path, str) and normalize_relative_path(path)
        }
        if not targets:
            return {"removed": [], "total": len(self.video_index)}

        removed = [item for item in self.video_index if item["relativePath"] in targets]
        if not removed:
            return {"removed": [], "total": len(self.video_index)}

        self.video_index = [
            item for item in self.video_index if item["relativePath"] not in targets
        ]
        self._refresh_lookup()
        await asyncio.to_thread(self._save_index)
        self.index_status = {
            **self.index_status,
            "lastBuiltAt": now_iso(),
            "lastReason": reason,
            "lastError": None,
        }
        return {"removed": removed, "total": len(self.video_index)}

    # Add restored files back into the index after validating current catalog rules.
    async def restore_indexed_videos(
        self, relative_paths: List[str], reason: str = "admin-restore"
    ) -> Dict[str, Any]:
        restored: List[Dict[str, Any]] = []
        for relative_path in relative_paths:
            item = self._index_item_from_relative_path(relative_path)
            if not item:
                continue
            self.video_index_by_path[item["relativePath"]] = item
            restored.append(item)

        if not restored:
            return {"restored": [], "total": len(self.video_index)}

        existing_paths = {item["relativePath"] for item in restored}
        self.video_index = [
            item
            for item in self.video_index
            if item["relativePath"] not in existing_paths
        ]
        self.video_index.extend(restored)
        self.video_index.sort(key=lambda item: item["relativePath"].lower())
        self._refresh_lookup()
        await asyncio.to_thread(self._save_index)
        self.index_status = {
            **self.index_status,
            "lastBuiltAt": now_iso(),
            "lastReason": reason,
            "lastError": None,
        }
        return {"restored": restored, "total": len(self.video_index)}

    def _index_item_from_relative_path(
        self, relative_path: str
    ) -> Optional[Dict[str, Any]]:
        normalized = normalize_relative_path(relative_path)
        if not normalized or Path(normalized).is_absolute():
            return None
        if any(part == ".." for part in normalized.split("/")):
            return None
        absolute_path = resolve_safe_path(self.assets_root, normalized)
        if not absolute_path or not absolute_path.is_file():
            return None
        if self._is_inside_cache_root(absolute_path):
            return None
        ext = absolute_path.suffix.lower()
        if ext not in VIDEO_EXTENSIONS:
            return None
        try:
            stat = absolute_path.stat()
        except OSError:
            return None
        return {
            "name": absolute_path.name,
            "relativePath": normalized,
            "size": stat.st_size,
            "modifiedAt": utc_iso_from_timestamp(stat.st_mtime),
            "extension": ext,
        }
