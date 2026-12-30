"""Preview a transaction against immutable package objects, then read back the mutation."""

from __future__ import annotations

import hashlib
import os
import shutil
import tempfile
from copy import deepcopy
from dataclasses import dataclass, replace
from pathlib import Path

from .availability import listing_path
from .diagnostics import (
    Issue,
    Report,
    compare,
    diagnose,
    in_package,
    inventory,
    listed_unit,
    read_unit,
    warehouse_unit,
)
from .health import batch_reason, donors
from .manager import Library
from .packages import (
    LibraryError,
    Package,
    copy_package,
    digest,
    files,
    inspect,
    inspect_copy,
    key_for,
)
from .paths import io_path
from .storage import change, destination


class Draft(Library):
    """Run the same planner used by Library without swapping directories or updating state."""

    def __init__(self, lib):
        self.folder, self.db, self.objects = lib.folder, lib.db, lib.objects
        self.home = lib.home
        self.errors = []
        self.pending = None
        self.reload()
        if self.rev != lib.rev:
            raise LibraryError("技能库已在其他窗口变化，请刷新后重试")

    def commit(self, state, title="", writes=None, undo=None):
        if self.pending is not None or not title:
            raise LibraryError("预览仅支持单次文件操作")
        self.pending = (state, title, writes or [], undo)

    def repair_many(self, before, requests, *, batch):
        grouped = {}
        goals = []
        seen = set()
        for target, donor, relative in requests:
            dest = in_package(target.path, relative)
            if (
                not dest
                or dest in seen
                or dest.exists()
                or target.uid not in before.units
                or before.units[target.uid].digest != target.digest
            ):
                raise LibraryError(
                    f"目标已变化、路径不安全或重复选择了文件，请重新体检。\n{relative}"
                )
            seen.add(dest)
            issue = next(
                (
                    i
                    for i in before.issues
                    if i.rule == "missing" and i.ids == [target.uid] and i.missing == relative
                ),
                None,
            )
            if issue is None:
                raise LibraryError(f"未检出对应的包内缺失引用，请重新体检。\n{dest}")
            goal = RepairGoal(issue, donor.uid, donor.digest)
            goal.validate(before, batch)
            grouped.setdefault(target.uid, []).append(goal)
            goals.append(goal)
        if not goals:
            raise LibraryError("请选择要补齐的文件")
        writes = []
        for uid, additions in grouped.items():
            target = before.units[uid]
            rid = next(
                (k for k, root in self.roots.items() if Path(root["path"]) == target.path.parent),
                None,
            )
            if not rid or target.readonly or target.managed or not target.digest:
                raise LibraryError("目标已变更或受保护，无法补齐文件")
            leaf = target.path.name
            with tempfile.TemporaryDirectory(dir=io_path(self.folder)) as temporary:
                package = Path(temporary) / leaf
                copy_package(target.path, package, target.digest)
                for goal in additions:
                    donor = before.units[goal.donor]
                    relative = goal.issue.missing
                    src = in_package(donor.source, relative)
                    added = in_package(package, relative)
                    if not src or not added or added.exists():
                        raise LibraryError(f"无法安全补齐文件 {relative}")
                    added.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src, added, follow_symlinks=False)
                    if not added.is_file() or in_package(package, relative) is None:
                        raise LibraryError(f"来源在复制时变化 {relative}")
                    goal.sha256 = file_sha(added)
                    if goal.sha256 != file_sha(src):
                        raise LibraryError(f"预览期间文件内容已变化 {src}")
                code = inspect(package).digest
                self.preserve(package, code)
            writes.append(change(rid, leaf, target.digest, code))
        for key in {g.donor for g in goals}:
            donor = before.units[key]
            if digest(donor.source) != donor.digest:
                raise LibraryError(f"来源在预览期间发生变化 {donor.path}")
        title = (
            f"批量补齐 · {len(goals)} 个文件 · {len(writes)} 份技能"
            if batch
            else f"补齐引用 · {target.name} · {goals[0].issue.missing}"
        )
        self.commit(deepcopy(self.state), title, writes)
        return goals


def file_sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


@dataclass
class RepairGoal:
    issue: Issue
    donor: str
    digest: str
    sha256: str = ""

    @property
    def uid(self):
        return self.issue.ids[0]

    def validate(self, report, batch):
        if self.uid not in report.units:
            raise LibraryError("目标已变化，请重新体检")
        target = report.units[self.uid]
        options = donors(report, self.issue)
        if batch and (reason := batch_reason(target, self.issue.missing, options)):
            raise LibraryError(f"{target.name} · {self.issue.missing}\n{reason}")
        if not any(u.uid == self.donor and u.digest == self.digest for u in options):
            raise LibraryError(f"修复来源已变化，请重新体检。\n{self.issue.missing}")

    def expectation(self, plan):
        original = plan.before.units[self.uid]
        return {
            "issue": self.issue.identity,
            "name": original.name,
            "file": self.issue.missing,
            "target": str(original.path),
            "source": str(plan.before.units[self.donor].path),
            "expected_sha256": self.sha256,
            "expected_package": plan.predicted.units[self.uid].digest,
        }


def verify_files(checks, actual):
    """Read only targets in the new inventory, never a path supplied solely by history."""
    results = []
    present = {i.identity for i in actual.issues}
    packages = {}
    for check in checks:
        target = actual.units.get(os.path.normcase(check["target"]))
        item = dict(check, actual_sha256="", state=target.state if target else "未找到来源")
        result = "未核实"
        try:
            if (
                not target
                or target.problem
                or target.listing
                or not target.digest
                or target.source != target.path
                or target.name != check["name"]
            ):
                reason = "目标缺失、已更换或不可完整读取，无法证明已修复"
            elif check["issue"] in present:
                result, reason = "仍存在", "复查仍检出原缺失引用"
            elif not (path := in_package(target.path, check["file"])) or not path.is_file():
                reason = "无法回读普通文件，请检查目标路径"
            else:
                item["actual_sha256"] = file_sha(path)
                # The disk may have changed after inventory, including a sibling file.
                # Share one fresh package read across all files repaired in this copy.
                if target.path not in packages:
                    packages[target.path] = digest(target.path)
                if item["actual_sha256"] != check["expected_sha256"]:
                    result, reason = "内容不符", "回读文件与确认的来源内容不同"
                elif (
                    target.digest != check["expected_package"]
                    or packages[target.path] != target.digest
                ):
                    reason = "文件内容吻合，但技能包与预览不一致"
                else:
                    result, reason = "已修复", "文件指纹与预览一致，整包匹配，原问题未再检出"
        except (OSError, ValueError, RuntimeError) as exc:
            reason = f"文件回读失败 · {exc}"
        results.append(dict(item, result=result, reason=reason))
    return results


def scan(lib, snapshot, project):
    snapshot = snapshot.for_project(project)
    rows = lib.inventory()
    report = diagnose(
        inventory(lib, rows, snapshot, project), snapshot.warning, lib.errors, home=lib.home
    )
    report.project = project.resolve() if project else None
    return report


def affected(old, new):
    notes = []
    if old and new and old.description != new.description:
        notes.append("触发描述变化")
    if old and new and old.body != new.body:
        notes.append("主指令变化")
    if new:
        paths = {p.as_posix() for p in files(new.source) if (io_path(new.source) / p).is_file()}
        previous = set()
        if old and old.digest and io_path(old.source).is_dir():
            previous = {
                p.as_posix() for p in files(old.source) if (io_path(old.source) / p).is_file()
            }
        for p in sorted(paths - previous):
            if p.startswith("scripts/") or p.endswith(
                (".py", ".ps1", ".cmd", ".sh", ".js", ".exe")
            ):
                notes.append("新增可执行内容  " + p)
        notes.extend("删除文件  " + p for p in sorted(previous - paths))
    return notes


@dataclass
class Plan:
    library: Path
    rev: int
    pending: tuple
    before: Report
    predicted: Report
    details: list[str]
    goals: list[RepairGoal]
    batch: bool
    host_evidence: tuple
    client_conflicts: int = 0

    @property
    def title(self):
        return self.pending[1]

    def apply(self, lib, snapshot, project):
        if self.library != lib.folder or lib.rev != self.rev:
            raise LibraryError("预览后技能库已变化，请重新检查")
        if (
            self.before.project != (project.resolve() if project else None)
            or snapshot.for_project(project) is not snapshot
            or snapshot.evidence() != self.host_evidence
        ):
            raise LibraryError("预览后项目或清单已变化，请重新检查")
        if self.goals:
            current = scan(Draft(lib), snapshot, project)
            for goal in self.goals:
                goal.validate(current, self.batch)
        # A pre-write listing cannot tell us whether a removed installation is
        # still loaded. Keep the immediate file check separate from fresh host
        # evidence, which may legitimately report the same path again.
        state, _, writes, _ = self.pending
        removed = {
            Path(state["roots"][w["root"]]["path"]) / w["leaf"]
            for w in writes
            if w["old"] and not w["new"]
        }
        if not removed.isdisjoint(snapshot.entries):
            snapshot = deepcopy(snapshot)
            for path in removed:
                snapshot.entries.pop(path, None)
                snapshot.names.pop(path, None)
        lib.commit(*self.pending)
        return scan(lib, snapshot, project)


def prepare(lib, snapshot, project, action, *args, **kwargs):
    if snapshot.for_project(project) is not snapshot:
        raise LibraryError("Codex 清单与预览项目不符，请重新核对")
    host_evidence = snapshot.evidence()
    draft = Draft(lib)
    before = scan(draft, snapshot, project)
    goals = []
    preview = ""
    batch = action == "repair_many"
    if action == "improve":
        from .improvements import plan_skill

        preview = plan_skill(draft, *args)
    elif batch or action == "repair":
        goals = draft.repair_many(before, args[0] if batch else [args], batch=batch)
    else:
        getattr(draft, action)(*args, **kwargs)
    if draft.pending is None:
        return None
    state, title, writes, undo = draft.pending
    units = dict(before.units)
    details = []
    for goal in goals:
        target = before.units[goal.uid]
        donor = before.units[goal.donor]
        relative = goal.issue.missing
        details.extend(
            [
                f"补齐  {target.name}  ·  {relative}",
                f"来源  {donor.path / relative}",
                f"目标  {target.path / relative}",
                f"SHA-256  {goal.sha256}",
                "",
            ]
        )
    owners = {
        (rid, leaf): k
        for k, item in state["items"].items()
        for rid, leaf in item["targets"].items()
    }
    for w in writes:
        rid, leaf = w["root"], w["leaf"]
        path = destination(state["roots"][rid], leaf)
        uid = os.path.normcase(str(path))
        old = units.pop(uid, None)
        code = w["new"]
        owner = owners.get((rid, leaf))
        if not code and not w["old"]:
            details.append(f"仅变更缺失目标登记  {path}")
            if owner:
                expected = Package(**state["items"][owner]["package"])
                pkg, problem = inspect_copy(path, expected)
                units[uid] = read_unit(
                    path, path, owner, pkg, snapshot.status(path), managed=True, problem=problem
                )
            elif project and (
                listed := listed_unit(path, key_for("observed", str(path)), snapshot)
            ):
                units[uid] = listed
            continue
        action_name = "移除" if not code else "替换" if w["old"] else "新增"
        details.append(f"{action_name}  {path}")
        if code:
            source = lib.object(code)
            pkg = inspect(source)
            if pkg.digest != code:
                raise LibraryError("预览快照已变化")
            # Stored objects are named by digest. Mirror inspect_copy when the
            # manifest omits a name, including a restored unmanaged directory.
            expected = Package(**state["items"][owner]["package"]) if owner else None
            if expected and expected.digest == code:
                pkg = expected
            u = read_unit(
                path, source, owner or uid, pkg, snapshot.status(path), managed=bool(owner)
            )
            if (not expected or expected.digest != code) and "name" not in u.header:
                u.name = path.name.strip()
            units[uid] = u
            details.extend(affected(old, u))
    # Include warehouse-only changes and adoption of an existing local source.
    for key in list(units):
        u = units[key]
        if u.warehouse:
            del units[key]
    for owner, item in state["items"].items():
        pkg = Package(**item["package"])
        if not item["targets"]:
            source = lib.object(pkg.digest)
            u = warehouse_unit(source, owner, pkg)
            units[u.uid] = u
            old = before.units.get(u.uid)
            if not old or old.digest != pkg.digest:
                details.append("仅仓库  " + pkg.name)
                details.extend(affected(old, u))
        for rid, leaf in item["targets"].items():
            uid = os.path.normcase(str(Path(state["roots"][rid]["path"]) / leaf))
            if uid not in units:
                continue
            u = units[uid]
            # Adoption and its undo change the baseline without rewriting the source.
            problem = u.problem
            if u.digest and problem in ("", "本地修改"):
                problem = "" if u.digest == pkg.digest else "本地修改"
            if not u.managed or (u.problem == "本地修改" and not problem):
                details.append(f"采用本地来源  {u.path}")
            units[uid] = replace(u, owner=owner, managed=True, problem=problem)
    if preview:
        details.extend(["", "SKILL.md 变更预览", preview])
    predicted = diagnose(units, snapshot.warning, draft.errors, home=draft.home)
    predicted.project = before.project
    updated = {
        os.path.normcase(str(Path(state["roots"][w["root"]]["path"]) / w["leaf"]))
        for w in writes
        if w["new"]
    }
    notes = []
    client_conflicts = 0
    for issue in predicted.issues:
        if issue.rule in {"client-ambiguity", "client-alias"} and updated.intersection(issue.ids):
            notes.extend((issue.title, issue.evidence, issue.advice, ""))
            client_conflicts += issue.rule == "client-ambiguity"
    details[:0] = notes
    # Candidate availability is a hypothetical scenario, never a runtime observation.
    incoming = {k for k, u in units.items() if k not in before.units and not u.warehouse}
    if incoming:
        simulated = diagnose(
            {k: replace(u, state="已启用") if k in incoming else u for k, u in units.items()},
            snapshot.warning,
            home=draft.home,
        )
        observed = {i.identity for i in predicted.issues}
        for i in simulated.issues:
            if i.identity not in observed and incoming.intersection(i.ids):
                details.append(
                    f"若新来源启用  ·  {i.title}  ·  "
                    + " / ".join(simulated.units[k].name for k in i.ids)
                )
    if not details:
        details.append(title + "  ·  仅变更仓库记录")
    return Plan(
        draft.folder,
        draft.rev,
        draft.pending,
        before,
        predicted,
        details,
        goals,
        batch,
        host_evidence,
        client_conflicts,
    )


def new_warnings(previous, actual):
    prior = {i["identity"] for i in previous["issues"] if i["level"] in ("严重", "警告")}
    return [
        i.title for i in actual.issues if i.identity not in prior and i.level in ("严重", "警告")
    ]


def receipt(plan, actual):
    if actual.project != plan.before.project:
        raise LibraryError("回读结果与预览项目不符，请重新核对")
    report = actual.serialize(plan.title)
    before = plan.before.serialize()
    report["delta"] = compare(before, report)
    report["changes"] = plan.details
    report["unexpected"] = compare(plan.predicted.serialize(), report)
    if plan.goals:
        report["verification"] = verify_files((g.expectation(plan) for g in plan.goals), actual)
        report["new_warnings"] = new_warnings(before, actual)
    return report


def recheck(stamp, previous, actual):
    if previous.get("project") and listing_path(previous["project"]) != actual.project:
        raise LibraryError("历史记录与复查项目不符，请重新核对")
    checks = previous["verification"]
    report = actual.serialize(f"重新验证 · {len(checks)} 个文件")
    report["verified_against"] = stamp
    report["verification"] = verify_files(checks, actual)
    report["new_warnings"] = new_warnings(previous, actual)
    report["delta"] = compare(previous, report)
    return report


def verification_summary(report):
    checks = report.get("verification", [])
    total = len(checks)
    fixed = sum(v["result"] == "已修复" for v in checks)
    summary = f"已修复 {fixed} / {total} 个文件"
    if total > fixed:
        summary += f"   ·   {total - fixed} 个需复核"
    return summary + f"   ·   新增严重或警告 {len(report.get('new_warnings', []))} 条"
