from dataclasses import dataclass
from typing import Optional

from app.shared.errors import InvalidRangeError


@dataclass(frozen=True)
class ByteRange:
    start: int
    end: int

    @property
    def content_length(self) -> int:
        return self.end - self.start + 1


def parse_range_header(range_header: Optional[str], size: int) -> Optional[ByteRange]:
    if not range_header:
        return None
    if not range_header.startswith("bytes="):
        raise InvalidRangeError("Unsupported range")
    value = range_header.replace("bytes=", "", 1).split(",", 1)[0].strip()
    start_raw, _, end_raw = value.partition("-")
    if not start_raw and not end_raw:
        raise InvalidRangeError("Invalid range")
    try:
        if start_raw:
            start = int(start_raw)
            end = int(end_raw) if end_raw else size - 1
        else:
            suffix = int(end_raw)
            if suffix <= 0:
                raise InvalidRangeError("Invalid range")
            start = max(0, size - suffix)
            end = size - 1
    except ValueError as error:
        raise InvalidRangeError("Invalid range") from error
    if start < 0 or end < start or end >= size:
        raise InvalidRangeError("Invalid range")
    return ByteRange(start=start, end=end)
