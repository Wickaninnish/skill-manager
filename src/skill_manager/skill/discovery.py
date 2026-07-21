"""Side-effect-free discovery and preview of external skill files."""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from pathlib import Path
from typing import Any, Iterable

from skill_manager.domain.canonical import CanonicalSkill
from skill_manager.skill.loader import SkillLoader


PLATFORM_LABELS = {
    "codex": "Codex",
    "claude": "Claude",
    "qoder": "Qoder",
    "cursor": "Cursor",
    "copilot": "GitHub Copilot",
    "chatgpt": "ChatGPT",
}


def standard_locations(
    home: str | Path | None = None,
    project: str | Path | None = None,
) -> list[dict[str, Any]]:
    """Return existing user/project standard locations without scanning them."""
    home_path = Path(home).expanduser() if home is not None else Path.home()
    project_path = Path(project).resolve() if project is not None else Path.cwd().resolve()

    specs = [
        (home_path / ".agents" / "skills", "codex", "用户级", "skills"),
        (home_path / ".codex" / "skills", "codex", "用户级（兼容）", "skills"),
        (home_path / ".claude" / "skills", "claude", "用户级", "skills"),
        (home_path / ".qoder" / "skills", "qoder", "用户级", "skills"),
        (home_path / ".qoderwork" / "skills", "qoder", "用户级（QoderWork）", "skills"),
        (project_path / ".agents" / "skills", "codex", "项目级", "skills"),
        (project_path / ".codex" / "skills", "codex", "项目级（兼容）", "skills"),
        (project_path / ".claude" / "skills", "claude", "项目级", "skills"),
        (project_path / ".qoder" / "skills", "qoder", "项目级", "skills"),
        (project_path / ".qoderwork" / "skills", "qoder", "项目级（QoderWork）", "skills"),
        (project_path / ".cursor" / "rules", "cursor", "项目级", "rules"),
        (project_path / ".github" / "instructions", "copilot", "项目级", "instructions"),
    ]
    return [
        {"path": path, "platform": platform, "scope": scope, "kind": kind}
        for path, platform, scope, kind in specs
        if path.exists()
    ]


def content_fingerprint(skill: CanonicalSkill) -> str:
    """Hash user-visible semantics, excluding ID, origin path and adapter metadata."""
    value = {
        "name": skill.name,
        "description": skill.description,
        "triggers": skill.triggers,
        "instructions": skill.instructions,
        "examples": [item.model_dump() for item in skill.examples],
        "resources": skill.resources,
    }
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _eligible(path: Path, platform: str | None) -> bool:
    name = path.name.lower()
    if platform in {"codex", "claude", "qoder"}:
        return name == "skill.md"
    if platform == "cursor":
        return path.suffix.lower() == ".mdc"
    if platform == "copilot":
        return name == "copilot-instructions.md" or name.endswith(".instructions.md")
    if platform == "chatgpt":
        return path.suffix.lower() == ".json"
    return (
        name == "skill.md"
        or path.suffix.lower() in {".mdc", ".json"}
        or name == "copilot-instructions.md"
        or name.endswith(".instructions.md")
    )


def _excluded(path: Path, manager_root: Path) -> bool:
    lowered = {part.lower() for part in path.parts}
    if ".system" in lowered or "plugins" in lowered and "cache" in lowered:
        return True
    try:
        path.resolve().relative_to((manager_root / "data" / "skills").resolve())
        return True
    except ValueError:
        return False


def discover_path(
    path: str | Path,
    platform: str | None = None,
    scope: str = "所选文件夹",
    recursive: bool = True,
    manager_root: str | Path | None = None,
) -> list[dict[str, Any]]:
    """Parse eligible candidates from one path; never writes or registers skills."""
    root = Path(path).expanduser()
    managed_root = root if root.is_dir() else root.parent
    manager = Path(manager_root).resolve() if manager_root else Path.cwd().resolve()
    if not root.exists():
        return [{
            "path": str(root), "platform": platform or "未知", "scope": scope,
            "skill_id": "", "name": root.name, "status": "无效",
            "error": "路径不存在", "fingerprint": "", "_skill": None,
            "managed_root": str(managed_root),
        }]
    files: Iterable[Path]
    if root.is_file():
        files = [root]
    else:
        files = root.rglob("*") if recursive else root.glob("*")

    loader = SkillLoader()
    rows: list[dict[str, Any]] = []
    for file_path in files:
        if not file_path.is_file() or _excluded(file_path, manager):
            continue
        if not _eligible(file_path, platform):
            continue
        try:
            skill = loader.load_file(file_path, format_name=platform)
            rows.append({
                "path": str(file_path.resolve()),
                "platform": skill.source_format,
                "scope": scope,
                "skill_id": skill.id,
                "name": skill.name,
                "status": "新增",
                "error": "",
                "fingerprint": content_fingerprint(skill),
                "managed_root": str(managed_root.resolve()),
                "_skill": skill,
            })
        except Exception as exc:  # one invalid candidate must not abort the scan
            rows.append({
                "path": str(file_path.resolve()), "platform": platform or "未知",
                "scope": scope, "skill_id": "", "name": file_path.name,
                "status": "无效", "error": str(exc), "fingerprint": "", "_skill": None,
                "managed_root": str(managed_root.resolve()),
            })
    return rows


def classify_candidates(
    candidates: list[dict[str, Any]],
    managed: Iterable[CanonicalSkill],
    source_index: dict[str, dict[str, str]] | None = None,
) -> list[dict[str, Any]]:
    """Assign 新增/已管理/可更新/冲突/无效 without mutating either side."""
    source_index = source_index or {}
    by_id = {skill.id: skill for skill in managed}
    managed_fingerprints = {content_fingerprint(skill) for skill in by_id.values()}
    candidates_by_id: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in candidates:
        if row.get("skill_id"):
            candidates_by_id[row["skill_id"]].append(row)

    seen_fingerprints = set(managed_fingerprints)
    for row in candidates:
        if row.get("status") == "无效":
            continue
        skill_id = row["skill_id"]
        fingerprint = row["fingerprint"]
        siblings = candidates_by_id[skill_id]
        sibling_hashes = {item["fingerprint"] for item in siblings}
        existing = by_id.get(skill_id)
        if len(sibling_hashes) > 1:
            row["status"] = "冲突"
        elif fingerprint in seen_fingerprints:
            row["status"] = "已管理"
        elif existing is None:
            row["status"] = "新增"
            seen_fingerprints.add(fingerprint)
        elif source_index.get(skill_id, {}).get("path") == row["path"]:
            row["status"] = "可更新"
        else:
            row["status"] = "冲突"
    return candidates


def discover_standard(
    managed: Iterable[CanonicalSkill],
    source_index: dict[str, dict[str, str]] | None = None,
    home: str | Path | None = None,
    project: str | Path | None = None,
) -> list[dict[str, Any]]:
    manager = Path(project).resolve() if project else Path.cwd().resolve()
    candidates: list[dict[str, Any]] = []
    for spec in standard_locations(home=home, project=project):
        candidates.extend(discover_path(
            spec["path"], platform=spec["platform"], scope=spec["scope"],
            recursive=True, manager_root=manager,
        ))
    return classify_candidates(candidates, managed, source_index)
