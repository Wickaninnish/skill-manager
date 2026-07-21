"""Transactional persistence for platform-managed skills."""

from __future__ import annotations

import os
import re
import shutil
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Iterable

from .backup import BackupSnapshot, create_snapshot, tree_digest
from .managed_root import ManagedRoot, ManagedRootStore, ManagedSkillStateStore

if TYPE_CHECKING:
    from skill_manager.adapters.registry import AdapterRegistry
    from skill_manager.domain.canonical import CanonicalSkill


_EXT_MAP = {"chatgpt": ".json", "cursor": ".mdc"}
DEFAULT_SKILLS_DIR = "data/skills"


@dataclass(frozen=True)
class PersistenceResult:
    success: bool
    snapshot_path: str | None = None
    error: str | None = None


def _safe_name(value: str) -> str:
    cleaned = re.sub(r"[\\/:*?\"<>|]", "_", value).strip(" ._")
    return cleaned or "skill"


def _legacy_path(skill: "CanonicalSkill", skills_dir: str | Path) -> Path:
    safe_id = _safe_name(skill.id)
    extension = _EXT_MAP.get(skill.source_format, ".md")
    return Path(skills_dir) / f"{safe_id}{extension}"


def _new_platform_path(skill: "CanonicalSkill", managed: ManagedRoot) -> Path:
    local_name = skill.id.split(":", 1)[-1] or skill.name
    safe_name = _safe_name(local_name)
    if managed.platform in {"codex", "qoder", "claude"}:
        return Path(safe_name) / "SKILL.md"
    if managed.platform == "cursor":
        return Path(f"{safe_name}.mdc")
    if managed.platform == "copilot":
        return Path(f"{safe_name}.instructions.md")
    if managed.platform == "chatgpt":
        return Path(f"{safe_name}.json")
    raise ValueError(f"Unsupported platform: {managed.platform}")


def _relative_target(skill: "CanonicalSkill", managed: ManagedRoot) -> Path:
    root = managed.path.resolve()
    if skill.source_path:
        source = Path(skill.source_path).expanduser().resolve()
        relative: Path | None
        try:
            relative = source.relative_to(root)
        except ValueError:
            relative = None
        if relative is not None:
            return relative
    return _new_platform_path(skill, managed)


def _publish_managed(
    skills: list["CanonicalSkill"],
    adapter_registry: "AdapterRegistry",
    managed: ManagedRoot,
    operation: str,
) -> PersistenceResult:
    root = managed.path.resolve()
    for skill in skills:
        if skill.source_format != managed.platform:
            return PersistenceResult(
                False,
                error=(
                    f"Skill {skill.id} uses {skill.source_format}, "
                    f"but the active platform is {managed.platform}"
                ),
            )

    snapshot: BackupSnapshot | None = None
    stage = root.parent / f".{root.name}.publish.{uuid.uuid4().hex}"
    previous = root.parent / f".{root.name}.previous.{uuid.uuid4().hex}"
    failed_publication = root.parent / f".{root.name}.failed.{uuid.uuid4().hex}"
    moved_previous = False
    published = False
    try:
        snapshot = create_snapshot(root, managed.backups, operation)
        shutil.copytree(snapshot.content_path, stage, symlinks=True)

        for skill in skills:
            relative = _relative_target(skill, managed)
            target = stage / relative
            resolved_parent = target.parent.resolve()
            if resolved_parent != stage.resolve() and stage.resolve() not in resolved_parent.parents:
                raise ValueError(f"Skill path escapes the managed root: {skill.source_path}")
            if skill.metadata.get("_sm_deprecated", False):
                if target.name.lower() == "skill.md" and target.parent != stage:
                    if target.parent.exists():
                        shutil.rmtree(target.parent)
                elif target.exists() or target.is_symlink():
                    target.unlink()
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            serialized = adapter_registry.serialize_skill(skill, managed.platform)
            temporary = target.with_name(f".{target.name}.{uuid.uuid4().hex}.tmp")
            temporary.write_text(serialized, encoding="utf-8")
            os.replace(temporary, target)
            parsed = adapter_registry.parse_file(target, format_name=managed.platform)
            if parsed.id != skill.id:
                raise RuntimeError(
                    f"Serialized skill identity changed: {skill.id} -> {parsed.id}"
                )

        if tree_digest(root) != snapshot.digest:
            raise RuntimeError("Skills directory changed before publication")

        root.rename(previous)
        moved_previous = True
        stage.rename(root)
        published = True
        ManagedSkillStateStore().save_many(skills, managed.id)
        moved_previous = False
        try:
            shutil.rmtree(previous)
        except OSError:
            pass
        return PersistenceResult(True, snapshot_path=str(snapshot.path))
    except Exception as exc:
        if moved_previous and previous.exists():
            if published and root.exists():
                root.rename(failed_publication)
            if not root.exists():
                previous.rename(root)
            if failed_publication.exists():
                shutil.rmtree(failed_publication)
        if stage.exists():
            shutil.rmtree(stage)
        return PersistenceResult(
            False,
            snapshot_path=str(snapshot.path) if snapshot else None,
            error=str(exc),
        )


def persist_skills(
    skills: Iterable["CanonicalSkill"],
    adapter_registry: "AdapterRegistry",
    *,
    operation: str = "update",
    skills_dir: str | Path = DEFAULT_SKILLS_DIR,
) -> PersistenceResult:
    """Persist a group as one backed-up operation."""

    items = list({skill.id: skill for skill in skills}.values())
    if not items:
        return PersistenceResult(True)
    managed = ManagedRootStore().get_active()
    if managed is not None:
        return _publish_managed(items, adapter_registry, managed, operation)

    destination = Path(skills_dir)
    destination.mkdir(parents=True, exist_ok=True)
    try:
        for skill in items:
            target = _legacy_path(skill, destination)
            target.write_text(
                adapter_registry.serialize_skill(skill, skill.source_format),
                encoding="utf-8",
            )
        return PersistenceResult(True)
    except Exception as exc:
        return PersistenceResult(False, error=str(exc))


def persist_skill(
    skill: "CanonicalSkill",
    adapter_registry: "AdapterRegistry",
    skills_dir: str | Path = DEFAULT_SKILLS_DIR,
) -> bool:
    """Backward-compatible single-skill wrapper."""

    return persist_skills(
        [skill],
        adapter_registry,
        operation="update",
        skills_dir=skills_dir,
    ).success
