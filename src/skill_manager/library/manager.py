"""Hybrid library: undisplaced local packages and content-addressed managed copies."""

from __future__ import annotations

import os
from collections.abc import Iterable
from copy import deepcopy
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .packages import (
    LibraryError,
    Package,
    difference,
    inspect,
    inspect_copy,
    key_for,
    linked,
    metadata,
    plugin_path,
    transaction_folder,
)
from .paths import children, clean_path, io_path
from .sources import Candidate, Catalog
from .storage import Store, change, destination, protected, signature


def effective_undos(events: Iterable[dict]) -> set[int]:
    """A reversed undo no longer cancels its target, even in a longer chain."""
    cancelled: set[int] = set()
    for event in sorted(events, key=lambda e: e["id"], reverse=True):
        if event["id"] not in cancelled and event.get("undo") is not None:
            cancelled.add(event["undo"])
    return cancelled


def standard_roots(home: Path, project: Path | None = None) -> list[tuple[str, Path, bool]]:
    specs = [
        ("Codex", ".agents/skills", False),
        ("Codex 兼容", ".codex/skills", False),
        ("Claude Code", ".claude/skills", False),
        ("OpenCode", ".config/opencode/skills", False),
        ("OpenCode 1 兼容", ".opencode/skills", False),
        ("Qoder", ".qoder/skills", False),
        ("Codex 内置", ".codex/skills/.system", True),
        ("Codex 插件", ".codex/plugins/cache", True),
        ("Claude 插件", ".claude/plugins/cache", True),
    ]
    found = [(name, home / p, ro) for name, p, ro in specs if io_path(home / p).is_dir()]
    if project:
        for name, p in [
            ("Codex", ".agents/skills"),
            ("Claude Code", ".claude/skills"),
            ("OpenCode", ".opencode/skills"),
            ("Qoder", ".qoder/skills"),
        ]:
            if io_path(project / p).is_dir():
                found.append((f"{name} · {project.name}", project / p, False))
    return found


@dataclass
class Row:
    key: str
    pkg: Package
    folder: Path
    origin: str
    targets: dict[str, str]
    status: dict[str, str]
    managed: bool
    readonly: bool
    category: str = ""
    tags: tuple[str, ...] = ()
    favorite: bool = False
    observed: str = ""
    copies: dict[str, tuple[Package, str]] = field(default_factory=dict)
    team_version: str = ""
    team_release_id: int = 0

    def needs_sync(self, rid=None) -> bool:
        """Only destinations explicitly selected by the user can fall out of sync."""
        return self.managed and any(
            value in {"已缺失", "本地修改", "需检查"} and (not rid or rid == key)
            for key, value in self.status.items()
        )

    @property
    def kind(self) -> str:
        if self.readonly:
            return "只读"
        return "仓库" if self.managed else "原地"

    @property
    def problem(self) -> str:
        return next((s for s in self.status.values() if s not in {"已同步", "原地", "只读"}), "")


class Library(Store):
    def __init__(self, folder: Path, home: Path | None = None):
        super().__init__(folder)
        self.home = (home or Path.home()).resolve()
        self.errors: list[str] = []
        self.recovery_warnings: list[str] = []
        if home and not self.state["discovered"]:
            self.discover(home)

    @property
    def roots(self) -> dict[str, dict]:
        return self.state["roots"]

    def register(self, name: str, path: Path, readonly: bool = False) -> str:
        path = path.expanduser().absolute()
        if not name.strip() or not io_path(path).is_dir() or path.parent == path:
            raise LibraryError("请填写平台名称并选择有效的技能父目录")
        real = path.resolve()
        if any(transaction_folder(part) for part in (*path.parts, *real.parts)):
            raise LibraryError("操作原件或暂存目录不能登记为平台，请先核对中断的操作")
        storage = io_path(self.folder)
        if io_path(real).is_relative_to(storage) or storage.is_relative_to(io_path(real)):
            raise LibraryError("平台目录与技能仓库不能重叠")
        if (io_path(real) / "SKILL.md").exists():
            raise LibraryError("请选择包含多个技能文件夹的上级目录")
        identity = clean_path(str(real)) if os.name == "nt" else real
        rid = key_for("root", os.path.normcase(str(identity)))
        if rid in self.roots:
            return rid
        readonly = readonly or protected(path) or protected(real) or path != real or linked(path)
        for root in self.roots.values():
            other = io_path(Path(root["path"]).resolve())
            if (
                other.is_relative_to(io_path(real)) or io_path(real).is_relative_to(other)
            ) and not (protected(real) or protected(other)):
                raise LibraryError("该目录与已有平台目录重叠")
        state = deepcopy(self.state)
        state["roots"][rid] = dict(
            name=name.strip(), path=str(path), readonly=readonly, active=True
        )
        self.commit(state)
        return rid

    def discover(self, home: Path, project: Path | None = None) -> None:
        self.home = home.resolve()
        for name, path, readonly in standard_roots(home, project):
            try:
                self.register(name, path, readonly)
            except (OSError, ValueError) as exc:
                self.errors.append(str(exc))
        if not self.state["discovered"]:
            state = deepcopy(self.state)
            state["discovered"] = True
            self.commit(state)

    def configure(self, rid: str, *, active: bool, readonly: bool) -> None:
        state = deepcopy(self.state)
        root = state["roots"][rid]
        base = Path(root["path"])
        if not readonly and (protected(base) or base.resolve() != base or linked(base)):
            raise LibraryError("系统、插件和链接目录只能以只读方式查看")
        root.update(active=active, readonly=readonly)
        self.commit(state)

    def organize(self, category: str, *, rename: str | None = None) -> None:
        state = deepcopy(self.state)
        name = (category if rename is None else rename).strip()
        if (rename is None and not name) or name in state["categories"]:
            raise LibraryError("分类名称为空或已存在")
        if rename is not None:
            state["categories"].remove(category)
            for label in state["labels"].values():
                if label.get("category") == category:
                    label["category"] = name
        if name:
            state["categories"].append(name)
        self.commit(state)

    def label(
        self,
        keys: Iterable[str],
        *,
        category: str | None = None,
        tags: Iterable[str] | None = None,
        favorite: bool | None = None,
    ) -> None:
        state = deepcopy(self.state)
        if category and category not in state["categories"]:
            raise LibraryError("分类不存在")
        values = {"favorite": favorite, "category": category}
        if tags is not None:
            values["tags"] = list(dict.fromkeys(t.strip() for t in tags if t.strip()))
        for key in keys:
            state["labels"].setdefault(key, {}).update(
                {k: v for k, v in values.items() if v is not None}
            )
        self.commit(state)

    def _folders(self, root: dict) -> Iterable[Path]:
        base = Path(root["path"])
        if any(transaction_folder(part) for part in base.parts):
            self.errors.append(f"已跳过原件或暂存目录 · {base}")
            return
        if not io_path(base).is_dir():
            self.errors.append(f"{root['name']} 目录离线 · {base}")
            return
        if protected(base):
            for directory, dirs, names in os.walk(base):
                here = Path(directory)
                dirs[:] = [
                    d
                    for d in dirs
                    if not transaction_folder(d)
                    and not linked(here / d)
                    and d not in {".git", "node_modules"}
                ]
                if "SKILL.md" in names:
                    yield here
                    dirs.clear()
        else:
            for p in children(base):
                if not p.name.startswith(".") and (io_path(p) / "SKILL.md").is_file():
                    yield p

    def inventory(self) -> list[Row]:
        self.reload()
        self.recovery_warnings = list(dict.fromkeys(self._recovery_blocks().values()))
        self.errors[:] = self.recovery_warnings
        rows = []
        occupied = set()
        for key, item in self.state["items"].items():
            pkg = Package(**item["package"])
            status = {}
            copies = {}
            for rid, leaf in item["targets"].items():
                root = self.roots[rid]
                target = Path(root["path"]) / leaf
                occupied.add(target)
                try:
                    if not root["active"] or not io_path(target.parent).is_dir():
                        status[rid] = "已停用" if not root["active"] else "离线"
                    elif root["readonly"]:
                        status[rid] = "只读"
                    else:
                        current = signature(destination(root, leaf))
                        status[rid] = (
                            "已同步"
                            if current == pkg.digest
                            else "已缺失"
                            if current is None
                            else "本地修改"
                        )
                except (OSError, ValueError):
                    status[rid] = "需检查"
                # Read-only restricts writes but does not establish the installed version.
                if status[rid] not in ("已同步", "已停用", "离线"):
                    copies[rid] = inspect_copy(target, pkg)
            rows.append(
                Row(
                    key,
                    pkg,
                    self.object(pkg.digest),
                    item["origin"],
                    dict(item["targets"]),
                    status,
                    True,
                    False,
                    copies=copies,
                    team_version=item.get("team_version", ""),
                    team_release_id=item.get("team_release_id", 0),
                )
            )
        for rid, root in self.roots.items():
            if not root["active"]:
                continue
            try:
                for p in self._folders(root):
                    if p in occupied:
                        continue
                    occupied.add(p)
                    leaf = str(p.relative_to(root["path"]))
                    key = key_for("local", rid, leaf)
                    plugin = plugin_path(p) is not None
                    ro = root["readonly"] or plugin or linked(p) or p.parent.resolve() != p.parent
                    try:
                        try:
                            pkg = inspect(p, plugin_preview=plugin)
                        except LibraryError:
                            name, desc, version = metadata(p, plugin_preview=plugin)
                            pkg = Package(name, desc, version, p.name, "")
                            ro = True
                        status = {rid: "只读" if ro else "原地"}
                        rows.append(Row(key, pkg, p, "", {rid: leaf}, status, False, ro))
                    except (OSError, ValueError) as exc:
                        self.errors.append(f"{p} · {exc}")
            except (OSError, ValueError) as exc:
                self.errors.append(f"{root['name']} · {exc}")
        for row in rows:
            label = self.state["labels"].get(row.key, {})
            row.category = label.get("category", "")
            row.tags = tuple(label.get("tags", []))
            row.favorite = label.get("favorite", False)
        return sorted(rows, key=lambda r: (r.pkg.name.casefold(), r.key))

    def _attach(
        self, key: str, item: dict, roots: Iterable[str], state: dict, writes: list[dict]
    ) -> None:
        for rid in dict.fromkeys(roots):
            targets = item["targets"]
            leaf = targets.get(rid, item["package"]["slug"])
            path = destination(self.roots[rid], leaf)
            current = signature(path)
            wanted = item["package"]["digest"]
            if rid in targets:
                if current == wanted:
                    continue
                if current is not None:
                    raise LibraryError(f"检测到本地修改，已跳过覆盖\n{path}")
            elif current is not None or any(
                k != key and v["targets"].get(rid, "").casefold() == leaf.casefold()
                for k, v in state["items"].items()
            ):
                raise LibraryError(f"已有同名技能或安装记录，请先核对来源\n{path}")
            writes.append(change(rid, leaf, None, wanted))
            targets[rid] = leaf

    def install(self, candidates: list[Candidate], roots: list[str]) -> None:
        if not candidates:
            raise LibraryError("请选择至少一个技能")
        state, writes = deepcopy(self.state), []
        for c in candidates:
            if c.origin.startswith("team://"):
                raise LibraryError("请从团队目录安装已发布的版本")
            key = key_for("source", c.origin, c.subdir)
            if key in state["items"]:
                raise LibraryError(f"{c.package.name} 已在仓库，请使用同步或检查更新")
            self.preserve(c.path, c.package.digest, source=True)
            item = dict(
                origin=c.origin,
                subdir=c.subdir,
                package=asdict(c.package),
                upstream_digest=c.package.digest,
                targets={},
            )
            state["items"][key] = item
            self._attach(key, item, roots, state, writes)
        self.commit(state, f"安装 {names(candidates)}", writes)

    def _team_release(self, candidate, version, release_id, roots):
        """Use the ordinary preview and commit path for team distributions."""
        from ..team.integration import _stage_release

        _stage_release(self, candidate, version, release_id, roots)

    def _current(self, row: Row) -> dict:
        current = self.state["items"].get(row.key)
        if (
            not current
            or current["package"]["digest"] != row.pkg.digest
            or current["targets"] != row.targets
            or current.get("team_release_id", 0) != row.team_release_id
            or current.get("team_version", "") != row.team_version
        ):
            raise LibraryError("技能已变化，请刷新")
        return current

    def _check_local(self, row: Row) -> None:
        if len(row.targets) != 1:
            raise LibraryError("原地技能位置已变化，请刷新")
        rid, leaf = next(iter(row.targets.items()))
        if (
            rid not in self.roots
            or row.key != key_for("local", rid, leaf)
            or destination(self.roots[rid], leaf) != row.folder
            or row.key in self.state["items"]
            or any(
                item["targets"].get(rid, "").casefold() == leaf.casefold()
                for item in self.state["items"].values()
            )
        ):
            raise LibraryError("原地技能已纳管或来源目录已变化，请刷新")

    def sync(self, rows: list[Row], roots: list[str]) -> None:
        if not rows:
            raise LibraryError("请选择技能")
        state, writes = deepcopy(self.state), []
        for row in rows:
            if row.readonly:
                raise LibraryError("内置、插件、链接或只读技能不能纳管")
            if row.managed:
                item = deepcopy(self._current(row))
            else:
                self._check_local(row)
                self.preserve(row.folder, row.pkg.digest)
                item = dict(
                    origin="", subdir=".", package=asdict(row.pkg), targets=dict(row.targets)
                )
            state["items"][row.key] = item
            self._attach(row.key, item, roots, state, writes)
        if writes or state != self.state:
            self.commit(state, "同步 / 纳入仓库 " + row_names(rows), writes)

    def uninstall(self, rows: list[Row], roots: list[str], *, remove: bool = False) -> None:
        state, writes = deepcopy(self.state), []
        for row in rows:
            if row.readonly:
                raise LibraryError("只读技能不能卸载")
            if row.managed:
                self._current(row)
            else:
                self._check_local(row)
            for rid, leaf in row.targets.items():
                if not remove and rid not in roots:
                    continue
                path = destination(self.roots[rid], leaf)
                # Keep the absence check in the plan and history. A later user file
                # must not silently become this skill's copy on undo.
                missing = row.managed and signature(path) is None
                writes.append(change(rid, leaf, None if missing else row.pkg.digest, None))
                if row.managed:
                    del state["items"][row.key]["targets"][rid]
            if remove and row.managed:
                del state["items"][row.key]
        if not writes and state == self.state:
            raise LibraryError("没有匹配的安装位置")
        self.commit(state, "卸载 " + row_names(rows), writes)

    def check(self, rows: list[Row]) -> tuple[dict[str, Candidate], list[str]]:
        """Fetch each source once and pin offers to immutable, verified package bytes."""
        offers: dict[str, Candidate] = {}
        errors = []
        groups: dict[str, list[Row]] = {}
        for row in rows:
            if row.managed and row.origin and not row.origin.startswith("team://"):
                groups.setdefault(row.origin, []).append(row)
        for origin, related in groups.items():
            try:
                with Catalog(origin, self.folder) as catalog:
                    index = {c.subdir: c for c in catalog.rows}
                    for row in related:
                        item = self._current(row)
                        sub = item["subdir"]
                        if sub not in index:
                            errors.append(f"{row.pkg.name} · 来源不再提供该路径")
                            continue
                        c = index[sub]
                        if c.package.name != row.pkg.name:
                            errors.append(f"{row.pkg.name} · 来源标识改变，请重新预览")
                        elif c.package.digest not in (row.pkg.digest, item.get("upstream_digest")):
                            self.preserve(c.path, c.package.digest, source=True)
                            offers[row.key] = Candidate(
                                origin, sub, self.object(c.package.digest), c.package
                            )
            except Exception as exc:
                errors.append(f"{origin} · {exc}")
        return offers, errors

    def local_candidate(self, row: Row, rid: str) -> Candidate:
        item = self._current(row)
        path = destination(self.roots[rid], row.targets[rid])
        pkg = inspect(path)
        if pkg.name != row.pkg.name:
            raise LibraryError("本地技能名称已改变，请确认身份")
        return Candidate(item["origin"], item["subdir"], path, pkg)

    def reset_copy(self, row: Row, rid: str, seen: Candidate) -> None:
        """The user reviewed this local diff and chose to recover the repository copy."""
        item = self._current(row)
        leaf = item["targets"][rid]
        if destination(self.roots[rid], leaf) != seen.path:
            raise LibraryError("本地副本位置已变化")
        self.commit(
            deepcopy(self.state),
            "还原副本 " + row.pkg.name,
            [change(rid, leaf, seen.package.digest, row.pkg.digest)],
        )

    def update(self, pairs: list[tuple[Row, Candidate]], *, local: str | None = None) -> None:
        if not pairs:
            raise LibraryError("没有选中可更新的技能")
        state, writes = deepcopy(self.state), []
        for row, c in pairs:
            item = self._current(row)
            if item["origin"].startswith("team://") and local not in row.targets:
                raise LibraryError("请从团队目录切换已发布的版本")
            if (item["origin"], item["subdir"], row.pkg.name) != (
                c.origin,
                c.subdir,
                c.package.name,
            ):
                raise LibraryError("更新来源或技能身份不匹配")
            self.preserve(c.path, c.package.digest)
            for rid, leaf in row.targets.items():
                target = destination(self.roots[rid], leaf)
                if rid == local:
                    if c.path != target or signature(target) != c.package.digest:
                        raise LibraryError("本地版本已改变")
                else:
                    writes.append(change(rid, leaf, row.pkg.digest, c.package.digest))
            state["items"][row.key]["package"] = asdict(c.package)
            if not local:
                state["items"][row.key]["upstream_digest"] = c.package.digest
        self.commit(
            state,
            ("采用本地版本 " if local else "更新 ") + row_names([r for r, _ in pairs]),
            writes,
        )

    def restore(self, event_id: int) -> None:
        events = self.history()
        event = next((e for e in events if e["id"] == event_id), None)
        if event is None:
            raise LibraryError("没有找到该操作记录，请刷新")
        cancelled = effective_undos(events)
        if event_id in cancelled:
            raise LibraryError("该操作已经撤销")
        # A later reinstall may be byte-for-byte identical to the old installation.
        # Only cancel pairs of actions actually reversed since the chosen event.
        affected = event_targets(event)
        for newer in events:
            if newer["id"] <= event_id:
                break
            if newer["id"] in cancelled:
                continue
            if newer["undo"] is not None and newer["undo"] > event_id:
                continue
            if event["items"].keys() & newer["items"].keys() or affected & event_targets(newer):
                raise LibraryError("技能或目标目录已有后续变更，请先撤销最近一次相关操作")
        state, writes = deepcopy(self.state), []
        recorded = {(w["root"], w["leaf"]) for w in event["files"]}
        for key, (old, new) in event["items"].items():
            if state["items"].get(key) != new:
                raise LibraryError("技能已有后续变更，请先撤销最近一次相关操作")
            if old:
                if signature(self.object(old["package"]["digest"])) != old["package"]["digest"]:
                    raise LibraryError("备份内容已改变")
                state["items"][key] = old
                # Older histories omitted a disk entry when detaching a missing copy.
                if event["undo"] is None:
                    for rid, leaf in old["targets"].items():
                        if (rid, leaf) not in recorded and (not new or rid not in new["targets"]):
                            writes.append(change(rid, leaf, None, None))
            else:
                del state["items"][key]
        for w in event["files"]:
            writes.append(change(w["root"], w["leaf"], w["new"], w["old"]))
        self.commit(state, "撤销 " + event["title"], writes, undo=event_id)


def event_targets(event: dict) -> set[tuple[str, str]]:
    paths = {(w["root"], w["leaf"].casefold()) for w in event["files"]}
    for pair in event["items"].values():
        for item in pair:
            if item:
                paths.update((rid, leaf.casefold()) for rid, leaf in item["targets"].items())
    return paths


def row_names(rows: list[Row]) -> str:
    return "、".join(r.pkg.name for r in rows)


def names(candidates: list[Candidate]) -> str:
    return "、".join(c.package.name for c in candidates)


def preview(row: Row, offer: Candidate) -> str:
    return difference(row.folder, offer.path)
