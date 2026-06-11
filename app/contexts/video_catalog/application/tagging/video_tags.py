from typing import Any, Dict, List, Optional, Set, Tuple

from app.contexts.video_catalog.application.tagging.token_tags import build_token_tags
from app.support.media_types import should_try_direct_playback


# Build the full tag list for one video response.
def build_video_tags(
    item: Dict[str, Any],
    media_info: Dict[str, Any],
    tag_keywords: Optional[List[Tuple[str, List[str]]]] = None,
) -> List[str]:
    tags: List[str] = []
    seen: Set[str] = set()

    def add(tag: Optional[str]) -> None:
        if tag and tag not in seen:
            seen.add(tag)
            tags.append(tag)

    text = f"{item['relativePath']} {item['name']}".lower()
    for tag, keywords in tag_keywords or []:
        if any(keyword.lower() in text for keyword in keywords):
            add(tag)
    for tag in build_token_tags(item):
        add(tag)
    add(item["extension"].replace(".", "").upper())

    size = int(item.get("size") or 0)
    if size >= 3 * 1024 * 1024 * 1024:
        add("超大文件")
    elif size >= 1024 * 1024 * 1024:
        add("大文件")
    elif size and size <= 300 * 1024 * 1024:
        add("小体积")

    duration = media_info.get("duration")
    if duration:
        if duration < 10 * 60:
            add("短片")
        elif duration >= 60 * 60:
            add("长片")
        else:
            add("中等时长")

    width = media_info.get("width")
    height = media_info.get("height")
    if width and height:
        add("竖屏" if height > width else "横屏")
        if width >= 3840 or height >= 2160:
            add("4K")
        elif width >= 1920 or height >= 1080:
            add("高清")

    codec = media_info.get("videoCodec")
    if codec == "hevc":
        add("HEVC")
    elif codec == "h264":
        add("H.264")
    elif codec == "av1":
        add("AV1")
    add("可直放" if should_try_direct_playback(item["extension"], media_info) else "需转码")
    return tags[:32]
