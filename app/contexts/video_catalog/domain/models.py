from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class IndexedVideo:
    name: str
    relative_path: str
    size: int
    modified_at: str
    extension: str


@dataclass(frozen=True)
class MediaProbeInfo:
    video_codec: Optional[str] = None
    audio_codec: Optional[str] = None
    width: Optional[float] = None
    height: Optional[float] = None
    duration: Optional[float] = None
    probed: bool = False
    details_probed: bool = False
