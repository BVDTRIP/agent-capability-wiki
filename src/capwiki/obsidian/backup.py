from __future__ import annotations

import hashlib
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from capwiki.config.paths import InstancePaths
from capwiki.core.feedback import STAGE_FILES


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def create_backup(paths: InstancePaths) -> Path:
    """Create a SHA-256 verified zip archive of wiki, memory, data, and config."""
    paths.backups_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    zip_path = paths.backups_dir / f"capwiki-backup-{stamp}.zip"
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        feedback_files = tuple(paths.root / name for name in STAGE_FILES.values())
        for item in (paths.config_file, paths.wiki_dir, paths.memory_dir, paths.data_dir, paths.raw_dir, paths.root / ".obsidian", *feedback_files):
            if item.is_file():
                zf.write(item, arcname=item.relative_to(paths.root).as_posix())
            elif item.is_dir():
                for child in item.rglob("*"):
                    if child.is_file():
                        zf.write(child, arcname=child.relative_to(paths.root).as_posix())
    sha_path = zip_path.with_suffix(".zip.sha256")
    sha_path.write_text(f"{_sha256_file(zip_path)}  {zip_path.name}\n", encoding="utf-8")
    return zip_path


def verify_backup(zip_path: Path) -> bool:
    zip_path = Path(zip_path)
    sha_path = zip_path.with_suffix(".zip.sha256")
    if not zip_path.is_file() or not sha_path.is_file():
        return False
    expected = sha_path.read_text(encoding="utf-8").strip().split()[0]
    return _sha256_file(zip_path) == expected


def restore_backup(zip_path: Path, target_dir: Path) -> None:
    zip_path = Path(zip_path)
    target_dir = Path(target_dir).resolve()
    target_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path, "r") as zf:
        for member in zf.infolist():
            dest = (target_dir / member.filename).resolve()
            if not dest.is_relative_to(target_dir):
                raise ValueError(f"Unsafe zip member path: {member.filename}")
            zf.extract(member, target_dir)
