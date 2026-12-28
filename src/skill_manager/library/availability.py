"""A project-scoped Codex observation, separate from persistent installation records."""

from __future__ import annotations

import os
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from .manager import Row
from .packages import Package, inspect, key_for, linked, metadata, plugin_path
from .storage import protected


def clean_path(value: str) -> Path:
    if value.startswith("\\\\?\\UNC\\"):
        return Path("\\\\" + value[8:])
    return Path(value.removeprefix("\\\\?\\"))


def listing_path(value: str | Path) -> Path:
    """Fold lexical aliases without following links or probing host-provided paths."""
    return Path(os.path.normpath(clean_path(str(value))))


def plugin_release(folder: Path) -> Path | None:
    """Recognise marketplace/plugin/version and the backup/plugin/version layout."""
    rel = plugin_path(folder)
    if not rel or len(rel.parts) < 4:
        return None
    depth = 4 if rel.parts[1].startswith("plugin-backup-") else 3
    if len(rel.parts) <= depth:
        return None
    return folder.parents[len(rel.parts) - depth - 1]


def superseded(release: Path, loaded: Path) -> bool:
    """Only compare numeric releases within the same marketplace and plugin."""
    if loaded.parent != release.parent or loaded == release:
        return False
    old, current = release.name.split("."), loaded.name.split(".")
    return (
        len(old) == len(current)
        and all(n.isdecimal() for n in old + current)
        and tuple(map(int, old)) < tuple(map(int, current))
    )


@dataclass
class Snapshot:
    entries: dict[Path, bool] = field(default_factory=dict)
    warning: str = "未连接 Codex"
    releases: set[Path] = field(default_factory=set)
    names: dict[Path, str] = field(default_factory=dict)
    project: Path | None = None

    def __post_init__(self):
        # Older hosts may omit names. Never infer an identity from a folder slug.
        for path in self.entries.keys() - self.names.keys():
            try:
                if path.resolve() == path and not linked(path / "SKILL.md"):
                    self.names[path] = metadata(path, require_name=True)[0]
            except (ValueError, OSError, RuntimeError):
                continue

    def named(self, name: str) -> set[Path]:
        key = name.casefold()
        return {p for p in self.entries if self.names.get(p, "").casefold() == key}

    def for_project(self, project: Path | None) -> Snapshot:
        """Discard results from an earlier project, including any derived release state."""
        selected = listing_path(project) if project else None
        if self.project is None or self.project == selected:
            return self
        return Snapshot(warning="Codex 清单与所选项目不符，请重新核对", project=selected)

    def evidence(self):
        """Freeze the observation independently of mutable host reply containers."""
        return (
            self.project,
            self.warning,
            frozenset(self.entries.items()),
            frozenset(self.names.items()),
            frozenset(self.releases),
        )

    @classmethod
    def parse(cls, result: dict, project: Path) -> Snapshot:
        project = listing_path(project)
        records = [d for d in result["data"] if listing_path(d["cwd"]) == project]
        if len(records) != 1 or not isinstance(records[0].get("skills"), list):
            raise ValueError("Codex 未返回所选项目的清单")
        record = records[0]
        entries = {}
        names = {}
        releases = set()
        for skill in record["skills"]:
            path = listing_path(skill["path"])
            if (
                not path.is_absolute()
                or "\0" in str(path)
                or not isinstance(skill.get("enabled"), bool)
            ):
                raise ValueError("Codex 技能缺少路径或启用标记")
            if path.name.casefold() == "skill.md":
                path = path.parent
            name = skill.get("name")
            if isinstance(name, str) and name.strip():
                name = name.strip()
                if path in names and names[path].casefold() != name.casefold():
                    raise ValueError("Codex 同一路径返回多个技能名")
                names[path] = name
            if path in entries and entries[path] != skill["enabled"]:
                raise ValueError("Codex 同一路径返回不同启用状态")
            entries[path] = skill["enabled"]
            release = plugin_release(path)
            if release and skill["enabled"]:
                releases.add(release)
        return cls(
            entries,
            "Codex 返回了部分扫描错误" if record.get("errors") else "",
            releases,
            names,
            project,
        )

    def status(self, path: Path) -> str:
        if path in self.entries:
            return "已启用" if self.entries[path] else "已停用"
        plugin = plugin_path(path)
        if plugin and any(p.startswith("plugin-backup-") for p in plugin.parts[:2]):
            return "历史缓存"
        parts = {p.casefold() for p in path.parts}
        if self.warning or not parts.intersection({".codex", ".agents"}):
            return "未核实"
        if plugin:
            release = plugin_release(path)
            if (
                release
                and release not in self.releases
                and any(superseded(release, p) for p in self.releases)
            ):
                return "历史缓存"
            return "仅缓存"
        return "未加载"


def personal(row: Row) -> bool:
    # A manually read-only user directory is still a personal installation.
    if row.observed:
        return row.observed == "项目发现"
    return row.managed or not protected(row.folder)


def unregistered(roots, rows, snapshot: Snapshot, project: Path | None):
    """Project the host list without registering directories or creating write targets."""
    if not project:
        return
    snapshot = snapshot.for_project(project)
    listed = {Path(roots[k]["path"]) / leaf for row in rows for k, leaf in row.targets.items()}
    for path in sorted(snapshot.entries.keys() - listed):
        name = snapshot.names.get(path)
        pkg = Package(name or path.name, "仅有 Codex 清单信息，未登记此目录。", "", "", "")
        origin = "仅清单"
        if path.is_relative_to(project / ".agents" / "skills"):
            try:
                if path.resolve() == path and not linked(path / "SKILL.md"):
                    pkg = inspect(path)
                    origin = "项目发现"
            except (OSError, ValueError, RuntimeError):
                pass
        yield Row(
            key_for("observed", str(path)), pkg, path, "", {}, {}, False, True, observed=origin
        )


def group_rows(rows: list[Row]) -> dict[str, list[Row]]:
    groups = defaultdict(list)
    for row in rows:
        groups[row.pkg.name.casefold()].append(row)
    return dict(groups)


def status_summary(values) -> str:
    states = set(values)
    if len(states) == 1:
        return next(iter(states))
    if not states:
        return "仅仓库"
    return "部分启用" if "已启用" in states else "多种状态"


@dataclass(frozen=True)
class Source:
    row: Row
    locations: dict[str, Path]
    platforms: dict[str, str]
    states: dict[str, str]
    version: str

    @classmethod
    def describe(cls, row: Row, roots: dict, snapshot: Snapshot) -> Source:
        if row.observed:
            return cls(
                row,
                {"": row.folder},
                {"": row.observed + " · 只读"},
                {"": snapshot.status(row.folder)},
                row.pkg.version or "未标版本",
            )
        locations = {k: Path(roots[k]["path"]) / leaf for k, leaf in row.targets.items()}
        platforms = {k: roots[k]["name"] for k in locations}
        states = {k: snapshot.status(p) for k, p in locations.items()}
        release = plugin_release(row.folder)
        version = row.pkg.version or (f"插件 {release.name}" if release else "未标版本")
        if row.team_version:
            version = f"团队 {row.team_version}"
        if release:
            platforms = {k: f"{name} · {release.parent.name}" for k, name in platforms.items()}
        return cls(row, locations, platforms, states, version)

    @property
    def title(self) -> str:
        return "、".join(self.platforms.values()) or "本地仓库"

    @property
    def source_label(self) -> str:
        if self.row.team_version:
            return f"团队技能  ·  {self.row.origin.removeprefix('team://')[:8]}  ·  {self.title}"
        if self.row.managed:
            return self.row.origin or self.title
        folder = self.row.folder
        release = plugin_release(folder)
        parent = folder.relative_to(release).parent if release else Path(*folder.parts[-3:-1])
        return f"{self.title}   ·   {parent.as_posix()}"

    @property
    def fingerprint(self) -> str:
        return self.row.pkg.digest[:10] or "未计算"

    @property
    def summary(self) -> str:
        return status_summary(self.states.values())

    def version_at(self, path: Path) -> str:
        if not self.row.managed:
            return self.version
        for rid, location in self.locations.items():
            if location == path:
                if self.row.status[rid] == "已同步":
                    return self.version
                if rid in self.row.copies:
                    pkg, _ = self.row.copies[rid]
                    if pkg.digest:
                        return pkg.version or "未标版本"
        return "未核实"

    @property
    def info(self) -> str:
        lines = [f"{self.title}   ·   {self.version}   ·   {self.fingerprint}"]
        if self.row.team_version:
            lines.append(
                f"上次安装的团队版本 #{self.row.team_release_id}  ·  文件内版本 {self.row.pkg.version or '未标注'}"
            )
        if self.row.origin:
            lines.append(f"更新源  {self.row.origin}")
        for rid, path in self.locations.items():
            status = self.row.status.get(rid, "只读")
            if self.row.managed:
                status += f"  ·  副本版本 {self.version_at(path)}"
                if rid in self.row.copies:
                    pkg, problem = self.row.copies[rid]
                    if problem and pkg.digest:
                        status += f"  ·  {problem}  {pkg.digest[:10]}"
            lines.append(f"{self.states[rid]}  ·  {status}  ·  {path}")
        return "\n".join(lines)
