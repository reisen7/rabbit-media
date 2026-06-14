from dataclasses import dataclass, field
from typing import List


@dataclass(frozen=True)
class AdminPrincipal:
    username: str


@dataclass(frozen=True)
class AdminSession:
    token: str
    username: str
    expires_at: str


@dataclass
class MagnetFileInfo:
    """A file entry parsed from magnet/torrent metadata."""

    index: int
    path: str
    name: str
    size: int

    def to_dict(self) -> dict:
        return {
            "index": self.index,
            "path": self.path,
            "name": self.name,
            "size": self.size,
        }


@dataclass
class MagnetParseResult:
    """Result of parsing a magnet link's torrent metadata."""

    name: str
    files: List[MagnetFileInfo]
    total_size: int

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "files": [f.to_dict() for f in self.files],
            "totalSize": self.total_size,
        }
