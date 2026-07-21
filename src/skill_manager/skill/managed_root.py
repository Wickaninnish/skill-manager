"""Configuration and sidecar state for a managed skills directory."""

from __future__ import annotations

import hashlib
import json
import os
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from skill_manager.domain.canonical import CanonicalSkill


DEFAULT_ROOTS_PATH = Path("data/managed_roots.json")
DEFAULT_STATE_PATH = Path("data/managed_skill_state.json")
SUPPORTED_PLATFORMS = {"codex", "claude", "qoder", "cursor", "copilot", "chatgpt"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _atomic_json_write(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        temporary.write_text(
            json.dumps(value, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


@dataclass(frozen=True)
class ManagedRoot:
    """One Agent platform directory managed in place."""

    id: str
    platform: str
    skills_path: str
    backup_path: str
    recursive: bool = True
    created_at: str = ""

    @property
    def path(self) -> Path:
        return Path(self.skills_path)

    @property
    def backups(self) -> Path:
        return Path(self.backup_path)


class ManagedRootStore:
    """Persist the active root. Single-platform mode permits one active root."""

    def __init__(self, path: Path | str = DEFAULT_ROOTS_PATH):
        self.path = Path(path)

    def _load(self) -> dict[str, Any]:
        if not self.path.exists():
            return {"version": 1, "mode": "single-platform", "active_id": None, "roots": []}
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, TypeError):
            return {"version": 1, "mode": "single-platform", "active_id": None, "roots": []}
        if not isinstance(raw, dict):
            return {"version": 1, "mode": "single-platform", "active_id": None, "roots": []}
        raw.setdefault("version", 1)
        raw.setdefault("mode", "single-platform")
        raw.setdefault("active_id", None)
        raw.setdefault("roots", [])
        return raw

    def is_configured(self) -> bool:
        return self.path.exists()

    def _save(self, data: dict[str, Any]) -> None:
        _atomic_json_write(self.path, data)

    def list_all(self) -> list[ManagedRoot]:
        roots: list[ManagedRoot] = []
        for row in self._load().get("roots", []):
            try:
                roots.append(ManagedRoot(**row))
            except (TypeError, ValueError):
                continue
        return roots

    def get_active(self) -> ManagedRoot | None:
        data = self._load()
        active_id = data.get("active_id")
        for root in self.list_all():
            if root.id == active_id:
                return root
        return None

    def register(
        self,
        skills_path: Path | str,
        platform: str,
        *,
        backup_path: Path | str | None = None,
        recursive: bool = True,
    ) -> ManagedRoot:
        root = Path(skills_path).expanduser().resolve()
        if not root.is_dir():
            raise ValueError(f"Skills directory does not exist: {root}")
        internal_store = (Path.cwd() / "data" / "skills").resolve()
        if root == internal_store or internal_store in root.parents:
            raise ValueError("data/skills is a compatibility store, not a platform root")
        if platform not in SUPPORTED_PLATFORMS:
            raise ValueError("A concrete Agent platform is required")

        backup = (
            Path(backup_path).expanduser().resolve()
            if backup_path is not None
            else root.parent / f"{root.name}_backup"
        )
        if backup == root or backup.parent != root.parent:
            raise ValueError("Backup directory must be a sibling of the skills directory")

        identity = hashlib.sha256(
            f"{platform}\0{os.path.normcase(str(root))}".encode("utf-8")
        ).hexdigest()[:16]
        data = self._load()
        existing = {row.get("id"): row for row in data.get("roots", [])}
        created_at = existing.get(identity, {}).get("created_at") or _now()
        managed = ManagedRoot(
            id=identity,
            platform=platform,
            skills_path=str(root),
            backup_path=str(backup),
            recursive=recursive,
            created_at=created_at,
        )
        existing[identity] = asdict(managed)
        data["mode"] = "single-platform"
        data["active_id"] = identity
        data["roots"] = list(existing.values())
        self._save(data)
        return managed

    def activate(self, root_id: str) -> ManagedRoot:
        data = self._load()
        rows = data.get("roots", [])
        for row in rows:
            if row.get("id") == root_id:
                data["active_id"] = root_id
                self._save(data)
                return ManagedRoot(**row)
        raise KeyError(f"Unknown managed root: {root_id}")

    def clear_active(self) -> None:
        data = self._load()
        data["active_id"] = None
        self._save(data)


class ManagedSkillStateStore:
    """Store manager-only fields that platform formats cannot represent."""

    def __init__(self, path: Path | str = DEFAULT_STATE_PATH):
        self.path = Path(path)

    def _load(self) -> dict[str, Any]:
        if not self.path.exists():
            return {"version": 1, "skills": {}}
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, TypeError):
            return {"version": 1, "skills": {}}
        if not isinstance(raw, dict):
            return {"version": 1, "skills": {}}
        raw.setdefault("version", 1)
        raw.setdefault("skills", {})
        return raw

    @staticmethod
    def _state_for(skill: CanonicalSkill) -> dict[str, Any]:
        metadata = {
            key: value
            for key, value in (skill.metadata or {}).items()
            if key.startswith("_sm_")
        }
        return {
            "importance": (skill.metadata or {}).get("importance", 5),
            "metadata": metadata,
        }

    def apply(self, skills: Iterable[CanonicalSkill], root_id: str = "legacy") -> None:
        saved = self._load().get("skills", {}).get(root_id, {})
        for skill in skills:
            row = saved.get(skill.id)
            if not isinstance(row, dict):
                continue
            if "importance" in row:
                skill.metadata["importance"] = row["importance"]
            metadata = row.get("metadata")
            if isinstance(metadata, dict):
                skill.metadata.update(metadata)

    def save_many(
        self, skills: Iterable[CanonicalSkill], root_id: str = "legacy"
    ) -> None:
        data = self._load()
        rows = data.setdefault("skills", {}).setdefault(root_id, {})
        for skill in skills:
            rows[skill.id] = self._state_for(skill)
        _atomic_json_write(self.path, data)

    def remove_many(
        self, skill_ids: Iterable[str], root_id: str = "legacy"
    ) -> None:
        data = self._load()
        rows = data.setdefault("skills", {}).setdefault(root_id, {})
        for skill_id in skill_ids:
            rows.pop(skill_id, None)
        _atomic_json_write(self.path, data)
