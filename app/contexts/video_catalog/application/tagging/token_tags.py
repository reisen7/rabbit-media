import re
from typing import Any, Dict, List, Optional

from app.contexts.video_catalog.application.tagging.stop_words import TAG_STOP_WORDS


# Normalize one filename token into a usable tag.
def normalize_token_tag(token: str) -> Optional[str]:
    value = token.strip().strip("\"'()[]{}<>【】（）《》「」『』")
    value = re.sub(r"\.[a-z0-9]{2,5}$", "", value, flags=re.I)
    if len(value) < 2 or len(value) > 24:
        return None
    lower = value.lower()
    if lower in TAG_STOP_WORDS or re.match(r"^\d+$", value) or re.match(r"^\d{3,4}p$", value, re.I):
        return None
    if re.match(r"^(?:x?26[45]|h\.?26[45]|hevc|avc|av1|vp[89]|aac|mp3|opus|flac)$", value, re.I):
        return None
    return value


# Extract lightweight tags from a video's filename and relative path.
def build_token_tags(item: Dict[str, Any]) -> List[str]:
    source = f"{item['relativePath']} {item['name']}"
    tokens = re.split(r"[\\/\s._+\-|,，、;；:：#~!@%^&=()[\]{}<>【】（）《》「」『』]+", source)
    tags = []
    seen = set()
    for token in tokens:
        tag = normalize_token_tag(token)
        if tag and tag not in seen:
            seen.add(tag)
            tags.append(tag)
        if len(tags) >= 14:
            break
    return tags
