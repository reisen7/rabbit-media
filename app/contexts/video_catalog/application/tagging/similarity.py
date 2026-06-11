import re
from typing import Any, Dict, Set

from app.contexts.video_catalog.application.tagging.stop_words import TAG_STOP_WORDS


# Tokenize a video item for similarity scoring.
def similarity_tokens(item: Dict[str, Any]) -> Set[str]:
    text = f"{item['relativePath']} {item['name']}".lower()
    return {
        token
        for token in re.split(r"[^0-9a-z\u4e00-\u9fff]+", text)
        if len(token) >= 2 and token not in TAG_STOP_WORDS
    }


# Count how many similarity tokens two videos share.
def count_overlap(left: Set[str], right: Set[str]) -> int:
    return sum(1 for item in left if item in right)
