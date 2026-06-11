import argparse
import shutil
from pathlib import Path
from typing import List, Optional, Tuple

from app.support.utils import read_app_config, resolve_cache_root


# Build the old-path to new-path mapping for cache migration.
def legacy_cache_mappings(root_dir: Path, cache_root: Path) -> List[Tuple[Path, Path]]:
    return [
        (root_dir / ".video-index.json", cache_root / "video-index.json"),
        (root_dir / ".video-codec-cache.json", cache_root / "video-codec-cache.json"),
        (root_dir / ".thumb-cache", cache_root / "thumb"),
        (root_dir / ".transcode-cache", cache_root / "transcode"),
        (root_dir / ".subtitle-cache", cache_root / "subtitles"),
        (root_dir / ".ai-tag-cache", cache_root / "ai-tags"),
        (root_dir / ".understanding-cache", cache_root / "understanding"),
    ]


# Move all legacy cache paths into the configured cache root.
def migrate_legacy_cache_paths(root_dir: Path, cache_dir: Optional[Path] = None) -> None:
    root_dir = root_dir.resolve()
    config = read_app_config(root_dir)
    cache_root = (cache_dir or resolve_cache_root(root_dir, config)).resolve()
    cache_root.mkdir(parents=True, exist_ok=True)

    for legacy_path, cache_path in legacy_cache_mappings(root_dir, cache_root):
        move_legacy_cache_path(legacy_path, cache_path)


# Move one legacy file or directory, merging with the target when needed.
def move_legacy_cache_path(legacy_path: Path, cache_path: Path) -> None:
    if not legacy_path.exists():
        return
    if legacy_path.resolve() == cache_path.resolve():
        return
    cache_path.parent.mkdir(parents=True, exist_ok=True)

    if not cache_path.exists():
        legacy_path.replace(cache_path)
        return

    if legacy_path.is_dir() and cache_path.is_dir():
        merge_cache_dirs(legacy_path, cache_path)
        return

    if legacy_path.is_file() and cache_path.is_file():
        if legacy_path.stat().st_mtime > cache_path.stat().st_mtime:
            cache_path.unlink()
            legacy_path.replace(cache_path)
        else:
            legacy_path.unlink()


# Merge a legacy cache directory into an existing target directory.
def merge_cache_dirs(source_dir: Path, target_dir: Path) -> None:
    for source_child in source_dir.iterdir():
        target_child = target_dir / source_child.name
        if not target_child.exists():
            source_child.replace(target_child)
            continue

        if source_child.is_dir() and target_child.is_dir():
            merge_cache_dirs(source_child, target_child)
            continue

        if source_child.is_file() and target_child.is_file():
            if source_child.stat().st_mtime > target_child.stat().st_mtime:
                target_child.unlink()
                source_child.replace(target_child)
            else:
                source_child.unlink()
            continue

        if source_child.is_dir():
            shutil.rmtree(source_child)
        else:
            source_child.unlink()

    try:
        source_dir.rmdir()
    except OSError:
        pass


# Parse command-line arguments for the cache migration utility.
def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Move legacy cache files into the configured cache directory.")
    parser.add_argument("--root", default=".", help="Project root directory that contains config.json.")
    parser.add_argument("--cache-dir", default="", help="Optional cache directory override.")
    return parser.parse_args()


# Run the cache migration utility from the command line.
def main() -> None:
    args = parse_args()
    root_dir = Path(args.root)
    cache_dir = Path(args.cache_dir) if args.cache_dir else None
    migrate_legacy_cache_paths(root_dir, cache_dir=cache_dir)


if __name__ == "__main__":
    main()
