import asyncio
import math
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from app.contexts.video_catalog.application.tagging import build_video_tags, count_overlap, similarity_tokens
from app.support.media_types import normalize_probe_info


class VideoQueryMixin:
    # Return one paginated video result set with optional search and tag filters.
    async def get_videos_by_page(self, page: int, limit: int, search: str = "", tag: str = "") -> Dict[str, Any]:
        start = (page - 1) * limit
        end = start + limit
        items = self.video_index
        if search:
            keyword = search.lower()
            items = [
                item
                for item in items
                if keyword in item["relativePath"].lower() or keyword in item["name"].lower()
            ]

        if tag:
            tagged = []
            for item in items:
                video = await self.build_video_response(item)
                if tag in video["tags"]:
                    tagged.append(video)
            await asyncio.to_thread(self._save_codec_cache)
            return {
                "videos": tagged[start:end],
                "total": len(tagged),
                "page": page,
                "limit": limit,
                "totalPages": math.ceil(len(tagged) / limit) if tagged else 0,
                "tag": tag,
            }

        page_items = items[start:end]
        videos = await asyncio.gather(*(self.build_video_response(item) for item in page_items))
        await asyncio.to_thread(self._save_codec_cache)
        return {
            "videos": videos,
            "total": len(items),
            "page": page,
            "limit": limit,
            "totalPages": math.ceil(len(items) / limit) if items else 0,
        }

    # Aggregate tag counts from the current video index.
    async def get_tags(self, limit: int) -> Dict[str, List[Dict[str, Any]]]:
        counts: Dict[str, int] = {}
        for item in self.video_index:
            media_info = normalize_probe_info(self.codec_cache.get(f"{item['relativePath']}:{item['modifiedAt']}"))
            for tag in build_video_tags(item, media_info, self.tag_keywords):
                counts[tag] = counts.get(tag, 0) + 1
        tags = [
            {"name": name, "count": count}
            for name, count in sorted(counts.items(), key=lambda pair: (-pair[1], pair[0]))[:limit]
        ]
        return {"tags": tags}

    # Resolve a client-provided path list to indexed video responses.
    async def resolve_videos(self, files: List[str], max_files: int = 30) -> Dict[str, Any]:
        videos = []
        seen: Set[str] = set()
        for file_name in files:
            if not isinstance(file_name, str) or not file_name or file_name in seen:
                continue
            seen.add(file_name)
            if len(seen) > max_files:
                break
            item = self.get_indexed_video(file_name)
            if not item:
                continue
            source = await self.stat_indexed_video(item["relativePath"])
            if source:
                videos.append(await self.build_video_response(item, source["absolutePath"]))
        await asyncio.to_thread(self._save_codec_cache)
        return {"videos": videos}

    # Recommend recent unwatched videos from the current index.
    async def recommend_videos(self, watched: List[str], limit: int) -> Dict[str, Any]:
        watched_set = {item for item in watched if isinstance(item, str) and item}
        sorted_items = sorted(
            [item for item in self.video_index if item["relativePath"] not in watched_set],
            key=lambda item: item["modifiedAt"],
            reverse=True,
        )
        videos = []
        for item in sorted_items:
            if len(videos) >= limit:
                break
            source = await self.stat_indexed_video(item["relativePath"])
            if source:
                videos.append(await self.build_video_response(item, source["absolutePath"]))
        await asyncio.to_thread(self._save_codec_cache)
        return {"videos": videos}

    # Find videos similar to a target path using filename tokens and directory proximity.
    async def similar_videos(self, relative_path: str, watched: List[str], limit: int) -> Optional[Dict[str, Any]]:
        source = await self.stat_indexed_video(relative_path)
        if not source:
            return None
        target = source["indexedVideo"]
        target_tokens = similarity_tokens(target)
        target_dir = str(Path(target["relativePath"]).parent).replace("\\", "/")
        watched_set = {item for item in watched if isinstance(item, str) and item}
        scored = []
        for item in self.video_index:
            if item["relativePath"] == target["relativePath"]:
                continue
            score = count_overlap(target_tokens, similarity_tokens(item)) * 5
            item_dir = str(Path(item["relativePath"]).parent).replace("\\", "/")
            if item_dir == target_dir:
                score += 28
            if item["extension"] == target["extension"]:
                score += 4
            score += -10 if item["relativePath"] in watched_set else 6
            if score > 0:
                scored.append((score, item["relativePath"] in watched_set, item))
        scored.sort(key=lambda row: (row[1], -row[0], row[2]["modifiedAt"]))
        videos = []
        for _score, _watched, item in scored[:limit]:
            item_source = await self.stat_indexed_video(item["relativePath"])
            if item_source:
                videos.append(await self.build_video_response(item, item_source["absolutePath"]))
        return {"videos": videos}
