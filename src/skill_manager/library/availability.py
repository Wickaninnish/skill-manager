"""A project-scoped Codex observation, separate from persistent installation records."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from .manager import Row
from .packages import plugin_path
from .storage import protected


def clean_path(value: str) -> Path:
    if value.startswith("\\\\?\\UNC\\"):
        return Path("\\\\" + value[8:])
    return Path(value.removeprefix("\\\\?\\"))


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

    @classmethod
    def parse(cls, result: dict, project: Path) -> Snapshot:
        record = next(
            (d for d in result["data"] if clean_path(d["cwd"]) == project),
            None,
        )
        if not record or not isinstance(record.get("skills"), list):
            raise ValueError("Codex 未返回所选项目的清单")
        entries = {}
        releases = set()
        for skill in record["skills"]:
            path = clean_path(skill["path"])
            if not path.is_absolute() or not isinstance(skill.get("enabled"), bool):
                raise ValueError("Codex 技能缺少路径或启用标记")
            if path.name.casefold() == "skill.md":
                path = path.parent
            entries[path] = entries.get(path, False) or skill["enabled"]
            release = plugin_release(path)
            if release and skill["enabled"]:
                releases.add(release)
        return cls(entries, "Codex 返回了部分扫描错误" if record.get("errors") else "", releases)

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
    return row.managed or not protected(row.folder)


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
        locations = {k: Path(roots[k]["path"]) / leaf for k, leaf in row.targets.items()}
        platforms = {k: roots[k]["name"] for k in locations}
        states = {k: snapshot.status(p) for k, p in locations.items()}
        release = plugin_release(row.folder)
        version = row.pkg.version or (f"插件 {release.name}" if release else "未标版本")
        if release:
            platforms = {k: f"{name} · {release.parent.name}" for k, name in platforms.items()}
        return cls(row, locations, platforms, states, version)

    @property
    def title(self) -> str:
        return "、".join(self.platforms.values()) or "本地仓库"

    @property
    def source_label(self) -> str:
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

    @property
    def info(self) -> str:
        lines = [f"{self.title}   ·   {self.version}   ·   {self.fingerprint}"]
        if self.row.origin:
            lines.append(f"更新源  {self.row.origin}")
        for rid, path in self.locations.items():
            lines.append(f"{self.states[rid]}  ·  {self.row.status[rid]}  ·  {path}")
        return "\n".join(lines)
