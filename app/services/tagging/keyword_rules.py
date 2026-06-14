from typing import Any, Dict, List, Tuple

from app.support.utils import get_nested, normalize_string_list


# Read configured keyword rules for automatic tag matching.
def resolve_tag_keywords(config: Dict[str, Any]) -> List[Tuple[str, List[str]]]:
    raw = get_nested(config, ["tags", "keywords"], None)
    if raw is None:
        return []
    if not isinstance(raw, list):
        return []

    tag_keywords: List[Tuple[str, List[str]]] = []
    for entry in raw:
        tag = ""
        keywords_value: Any = None
        if isinstance(entry, dict):
            tag = str(entry.get("tag") or entry.get("name") or "").strip()
            keywords_value = entry.get("keywords", entry.get("matches"))
        elif isinstance(entry, (list, tuple)) and entry:
            tag = str(entry[0] or "").strip()
            keywords_value = entry[1] if len(entry) > 1 else None

        if not tag:
            continue
        keywords = normalize_string_list(keywords_value) if keywords_value is not None else [tag]
        if keywords:
            tag_keywords.append((tag, keywords))
    return tag_keywords
