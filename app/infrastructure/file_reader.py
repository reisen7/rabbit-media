from pathlib import Path
from typing import Iterator


def iter_file(path: Path, start: int, end: int, chunk_size: int) -> Iterator[bytes]:
    with path.open("rb") as file_obj:
        file_obj.seek(start)
        remaining = end - start + 1
        while remaining > 0:
            chunk = file_obj.read(min(chunk_size, remaining))
            if not chunk:
                break
            remaining -= len(chunk)
            yield chunk
