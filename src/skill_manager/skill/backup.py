"""Verified sibling snapshots and recovery for managed skills directories."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path


@dataclass(frozen=True)
class BackupSnapshot:
    path: Path
    content_path: Path
    digest: str
    operation: str
    created_at: str


def tree_digest(root: Path | str) -> str:
    """Hash relative names, entry types, file bytes and symlink targets."""

    base = Path(root)
    if not base.is_dir():
        raise ValueError(f"Directory does not exist: {base}")
    digest = hashlib.sha256()
    for entry in sorted(base.rglob("*"), key=lambda item: item.relative_to(base).as_posix()):
        relative = entry.relative_to(base).as_posix().encode("utf-8")
        digest.update(len(relative).to_bytes(8, "big"))
        digest.update(relative)
        if entry.is_symlink():
            digest.update(b"L")
            digest.update(os.readlink(entry).encode("utf-8"))
        elif entry.is_dir():
            digest.update(b"D")
        elif entry.is_file():
            digest.update(b"F")
            with entry.open("rb") as handle:
                while chunk := handle.read(1024 * 1024):
                    digest.update(chunk)
    return digest.hexdigest()


def create_snapshot(
    source_root: Path | str,
    backup_root: Path | str,
    operation: str,
) -> BackupSnapshot:
    """Create and verify a complete immutable snapshot before an operation."""

    source = Path(source_root).resolve()
    backups = Path(backup_root).resolve()
    if not source.is_dir():
        raise ValueError(f"Skills directory does not exist: {source}")
    if backups == source or backups.parent != source.parent:
        raise ValueError("Backup directory must be a sibling of the skills directory")

    before = tree_digest(source)
    created_at = datetime.now(timezone.utc).isoformat()
    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    safe_operation = "".join(
        character if character.isalnum() or character in "-_" else "-"
        for character in operation
    ).strip("-") or "change"
    final_path = backups / f"{timestamp}-{safe_operation}"
    temporary = backups / f".{final_path.name}.{uuid.uuid4().hex}.tmp"
    content = temporary / "skills"

    backups.mkdir(parents=True, exist_ok=True)
    try:
        shutil.copytree(source, content, symlinks=True)
        copied = tree_digest(content)
        after = tree_digest(source)
        if before != after:
            raise RuntimeError("Skills directory changed while the backup was being created")
        if copied != before:
            raise RuntimeError("Backup verification failed")
        manifest = {
            "version": 1,
            "operation": operation,
            "created_at": created_at,
            "source_path": str(source),
            "digest": before,
        }
        (temporary / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        temporary.rename(final_path)
    except Exception:
        if temporary.exists():
            shutil.rmtree(temporary)
        raise

    return BackupSnapshot(
        path=final_path,
        content_path=final_path / "skills",
        digest=before,
        operation=operation,
        created_at=created_at,
    )


def restore_snapshot(snapshot_path: Path | str, target_root: Path | str) -> None:
    """Restore a verified snapshot with a same-parent directory swap."""

    snapshot = Path(snapshot_path).resolve()
    target = Path(target_root).resolve()
    manifest_path = snapshot / "manifest.json"
    content = snapshot / "skills"
    if not manifest_path.is_file() or not content.is_dir():
        raise ValueError(f"Invalid backup snapshot: {snapshot}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    expected = manifest.get("digest")
    if not expected or tree_digest(content) != expected:
        raise RuntimeError("Backup snapshot is incomplete or has been modified")
    if Path(manifest.get("source_path", "")).resolve() != target:
        raise ValueError("Backup snapshot belongs to a different skills directory")

    stage = target.parent / f".{target.name}.restore.{uuid.uuid4().hex}"
    previous = target.parent / f".{target.name}.previous.{uuid.uuid4().hex}"
    shutil.copytree(content, stage, symlinks=True)
    if tree_digest(stage) != expected:
        shutil.rmtree(stage)
        raise RuntimeError("Restored staging directory failed verification")

    moved_previous = False
    try:
        if target.exists():
            target.rename(previous)
            moved_previous = True
        stage.rename(target)
    except Exception:
        if moved_previous and previous.exists() and not target.exists():
            previous.rename(target)
        if stage.exists():
            shutil.rmtree(stage)
        raise
    if previous.exists():
        shutil.rmtree(previous)


def restore_managed_snapshot(
    snapshot_path: Path | str,
    source_root: Path | str,
    backup_root: Path | str,
) -> BackupSnapshot:
    """Back up the current root, then restore one snapshot."""

    snapshot = Path(snapshot_path).resolve()
    backups = Path(backup_root).resolve()
    try:
        snapshot.relative_to(backups)
    except ValueError as exc:
        raise ValueError("Snapshot is outside the managed backup directory") from exc
    safety = create_snapshot(source_root, backups, "before-backup-restore")
    restore_snapshot(snapshot, source_root)
    return safety
