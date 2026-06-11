import shutil
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.support.media_types import VIDEO_EXTENSIONS
from app.support.utils import (
    normalize_relative_path,
    now_iso,
    read_json_file,
    resolve_safe_path,
    write_json_file,
)


class AdminTrashService:
    """Filesystem-backed recycle bin for administrator video deletes."""

    def __init__(self, trash_dir: Path, assets_root: Path) -> None:
        self.trash_dir = trash_dir
        self.assets_root = assets_root
        self.files_dir = self.trash_dir / "files"
        self.index_file = self.trash_dir / "trash-index.json"

    def ensure_trash_dir(self) -> None:
        self.files_dir.mkdir(parents=True, exist_ok=True)
        if not self.index_file.exists():
            write_json_file(self.index_file, [])

    def count(self) -> int:
        return len(self._load_items())

    def list_items(self, page: int, limit: int, search: str = "") -> Dict[str, Any]:
        items = self._load_items()
        keyword = search.strip().lower()
        if keyword:
            items = [
                item
                for item in items
                if keyword in item["relativePath"].lower()
                or keyword in item["name"].lower()
            ]
        total = len(items)
        start = (page - 1) * limit
        end = start + limit
        return {
            "items": items[start:end],
            "total": total,
            "page": page,
            "limit": limit,
            "totalPages": (total + limit - 1) // limit if total else 0,
        }

    def move_to_trash(self, sources: List[Dict[str, Any]]) -> Dict[str, Any]:
        self.ensure_trash_dir()
        items = self._load_items()
        moved: List[Dict[str, Any]] = []
        errors: List[Dict[str, str]] = []

        for source in sources:
            indexed = source.get("indexedVideo") or {}
            relative_path = normalize_relative_path(indexed.get("relativePath", ""))
            source_path = source.get("absolutePath")
            if not relative_path or not isinstance(source_path, Path):
                errors.append({"relativePath": relative_path, "error": "Invalid video source"})
                continue
            if not source_path.is_file():
                errors.append({"relativePath": relative_path, "error": "Video file is missing"})
                continue
            try:
                source_size = source_path.stat().st_size
            except OSError:
                source_size = 0

            item_id = uuid.uuid4().hex
            target_dir = self.files_dir / item_id
            target_dir.mkdir(parents=True, exist_ok=False)
            target_path = target_dir / source_path.name
            try:
                shutil.move(str(source_path), str(target_path))
            except OSError:
                shutil.rmtree(target_dir, ignore_errors=True)
                errors.append({"relativePath": relative_path, "error": "Failed to move video"})
                continue

            item = {
                "id": item_id,
                "name": str(indexed.get("name") or source_path.name),
                "relativePath": relative_path,
                "size": int(indexed.get("size") or source_size),
                "modifiedAt": str(indexed.get("modifiedAt") or ""),
                "extension": str(indexed.get("extension") or source_path.suffix).lower(),
                "deletedAt": now_iso(),
                "trashPath": (Path("files") / item_id / source_path.name).as_posix(),
            }
            items.append(item)
            moved.append(self._public_item(item))

        if moved:
            self._save_items(items)
        return {"items": moved, "errors": errors, "total": len(self._load_items())}

    def restore_items(self, item_ids: List[str]) -> Dict[str, Any]:
        self.ensure_trash_dir()
        items = self._load_items()
        selected = set(item_ids)
        restored: List[Dict[str, Any]] = []
        errors: List[Dict[str, str]] = []
        remaining: List[Dict[str, Any]] = []

        for item in items:
            item_id = str(item.get("id") or "")
            if item_id not in selected:
                remaining.append(item)
                continue
            source_path = self._trash_file_path(item)
            target_path = resolve_safe_path(self.assets_root, item["relativePath"])
            if not source_path or not source_path.is_file():
                errors.append({"id": item_id, "error": "Trash file is missing"})
                remaining.append(item)
                continue
            if not target_path:
                errors.append({"id": item_id, "error": "Original path is invalid"})
                remaining.append(item)
                continue
            if target_path.exists():
                errors.append({"id": item_id, "error": "Original path already exists"})
                remaining.append(item)
                continue

            target_path.parent.mkdir(parents=True, exist_ok=True)
            try:
                shutil.move(str(source_path), str(target_path))
                self._remove_empty_parent(source_path.parent, self.files_dir)
            except OSError:
                errors.append({"id": item_id, "error": "Failed to restore video"})
                remaining.append(item)
                continue

            restored.append(self._public_item(item))

        missing_ids = selected.difference({str(item.get("id") or "") for item in items})
        for missing_id in sorted(missing_ids):
            errors.append({"id": missing_id, "error": "Trash item not found"})

        if restored or errors:
            self._save_items(remaining)
        return {"items": restored, "errors": errors, "total": len(self._load_items())}

    def delete_items(self, item_ids: List[str]) -> Dict[str, Any]:
        self.ensure_trash_dir()
        items = self._load_items()
        selected = set(item_ids)
        deleted: List[Dict[str, Any]] = []
        errors: List[Dict[str, str]] = []
        remaining: List[Dict[str, Any]] = []

        for item in items:
            item_id = str(item.get("id") or "")
            if item_id not in selected:
                remaining.append(item)
                continue
            source_path = self._trash_file_path(item)
            if source_path and source_path.exists():
                try:
                    source_path.unlink()
                    self._remove_empty_parent(source_path.parent, self.files_dir)
                except OSError:
                    errors.append({"id": item_id, "error": "Failed to delete video"})
                    remaining.append(item)
                    continue
            deleted.append(self._public_item(item))

        missing_ids = selected.difference({str(item.get("id") or "") for item in items})
        for missing_id in sorted(missing_ids):
            errors.append({"id": missing_id, "error": "Trash item not found"})

        if deleted or errors:
            self._save_items(remaining)
        return {"items": deleted, "errors": errors, "total": len(self._load_items())}

    def _load_items(self) -> List[Dict[str, Any]]:
        self.ensure_trash_dir()
        raw = read_json_file(self.index_file, [])
        if not isinstance(raw, list):
            return []
        items = [self._coerce_item(item) for item in raw]
        items = [item for item in items if item]
        if len(items) != len(raw):
            self._save_items(items)
        items.sort(key=lambda item: item["deletedAt"], reverse=True)
        return items

    def _save_items(self, items: List[Dict[str, Any]]) -> None:
        self.trash_dir.mkdir(parents=True, exist_ok=True)
        write_json_file(self.index_file, items)

    def _coerce_item(self, item: Any) -> Optional[Dict[str, Any]]:
        if not isinstance(item, dict):
            return None
        item_id = str(item.get("id") or "").strip()
        relative_path = normalize_relative_path(str(item.get("relativePath") or ""))
        trash_path = normalize_relative_path(str(item.get("trashPath") or ""))
        extension = str(item.get("extension") or Path(relative_path).suffix).lower()
        if not item_id or not relative_path or not trash_path:
            return None
        if extension not in VIDEO_EXTENSIONS:
            return None
        if not self._trash_file_path({"trashPath": trash_path}):
            return None
        try:
            size = int(item.get("size") or 0)
        except (TypeError, ValueError):
            size = 0
        return {
            "id": item_id,
            "name": str(item.get("name") or Path(relative_path).name),
            "relativePath": relative_path,
            "size": size,
            "modifiedAt": str(item.get("modifiedAt") or ""),
            "extension": extension,
            "deletedAt": str(item.get("deletedAt") or ""),
            "trashPath": trash_path,
        }

    def _trash_file_path(self, item: Dict[str, Any]) -> Optional[Path]:
        resolved = resolve_safe_path(self.trash_dir, str(item.get("trashPath") or ""))
        if not resolved:
            return None
        try:
            resolved.relative_to(self.files_dir.resolve())
        except ValueError:
            return None
        return resolved

    def _public_item(self, item: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "id": item["id"],
            "name": item["name"],
            "relativePath": item["relativePath"],
            "size": item["size"],
            "modifiedAt": item["modifiedAt"],
            "extension": item["extension"],
            "deletedAt": item["deletedAt"],
        }

    def _remove_empty_parent(self, path: Path, stop_at: Path) -> None:
        stop = stop_at.resolve()
        current = path.resolve()
        while current != stop:
            try:
                current.rmdir()
            except OSError:
                return
            current = current.parent
