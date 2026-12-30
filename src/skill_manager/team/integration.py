"""Install published team artifacts through the normal local transaction planner."""

from __future__ import annotations

import re
import unicodedata
from copy import deepcopy
from dataclasses import asdict, dataclass
from pathlib import Path

from ..library.manager import Library, Row
from ..library.packages import key_for
from ..library.sources import Candidate
from ..library.storage import change, destination, signature
from ..library.validation import Draft, Plan, prepare
from .bundle import read_archive, safe_text
from .protocol import TeamError


def origin(team_id: str) -> str:
    if not isinstance(team_id, str) or not re.fullmatch("[a-f0-9]{32}", team_id):
        raise TeamError("无效的团队标识，请重新连接")
    return "team://" + team_id


def shareable(row: Row) -> bool:
    return (
        bool(row.pkg.digest)
        and not row.readonly
        and not row.observed
        and (row.managed or len(row.targets) == 1)
        and row.targets.keys() == row.status.keys()
        and all(s == ("已同步" if row.managed else "原地") for s in row.status.values())
    )


def _check_targets(lib, item):
    for rid, leaf in item["targets"].items():
        if (
            rid not in lib.roots
            or signature(destination(lib.roots[rid], leaf)) != item["package"]["digest"]
        ):
            raise TeamError("平台副本有本地修改或缺失，请先核对并同步")


def source(row: Row, lib: Library) -> Path:
    """Resolve a selected local source again before a publisher previews the package."""
    if not shareable(row):
        raise TeamError("请选择仓库中副本正常的技能或可写的原地技能")
    fresh = Draft(lib)
    if row.managed:
        item = fresh._current(row)
        if item["origin"] != row.origin or item["package"] != asdict(row.pkg):
            raise TeamError("待发布的技能来源或登记信息已变化，请刷新后重新选择")
        _check_targets(fresh, item)
        path = fresh.object(row.pkg.digest)
    else:
        fresh._check_local(row)
        path = row.folder
    fresh._check_pending(
        fresh.state, [{"root": rid, "leaf": leaf} for rid, leaf in row.targets.items()]
    )
    if row.folder != path or signature(path) != row.pkg.digest:
        raise TeamError("待发布的技能已变化，请刷新后重新选择")
    return path


def installed(lib: Library, team_id: str, release: dict) -> Row | None:
    if not isinstance(release, dict) or not isinstance(release.get("slug"), str):
        raise TeamError("无效的团队技能标识")
    key = key_for("source", origin(team_id), release["slug"])
    fresh = Draft(lib)
    if key not in fresh.state["items"]:
        return None
    return next((row for row in fresh.inventory() if row.key == key), None)


def _identity(value: str) -> str:
    return unicodedata.normalize("NFKC", value).casefold()


@dataclass(frozen=True)
class _TeamCandidate(Candidate):
    team_digest: str
    executable: dict[str, int]


def _stage_release(
    draft, candidate: _TeamCandidate, version: str, release_id: int, roots: list[str]
):
    """Keep all existing destinations and add only newly requested platforms."""
    pkg = candidate.package
    key = key_for("source", candidate.origin, candidate.subdir)
    state, writes = deepcopy(draft.state), []
    if any(not isinstance(rid, str) or rid not in draft.roots for rid in roots):
        raise TeamError("安装位置已变化，请重新选择")
    item = state["items"].get(key)
    if item is None:
        item = dict(origin=candidate.origin, subdir=candidate.subdir, targets={})
        state["items"][key] = item
        title = f"安装团队技能 {pkg.name} · {version}"
    else:
        current = item["package"]
        code = current["digest"]
        if (
            (item["origin"], item["subdir"]) != (candidate.origin, candidate.subdir)
            or _identity(current["name"]) != _identity(pkg.name)
            or not item.get("team_release_id")
            or not item.get("team_version")
        ):
            raise TeamError("团队来源或技能身份与本机记录不一致，请核对")
        # A local improvement can itself become the approved team release.
        # Recognize those exact bytes without replacing the author's copies.
        revised = item.get("upstream_digest") != code
        if revised and (
            not item.get("upstream_digest")
            or pkg.digest != code
            or item["team_release_id"] == release_id
        ):
            raise TeamError("仓库含本地改进，已保留原内容。请先备份并核对，撤销改进后再切换版本")
        if signature(draft.object(code)) != code:
            raise TeamError("已安装的仓库快照已变化，请先核对")
        _check_targets(draft, item)
        if item["team_release_id"] == release_id:
            if (
                item["team_version"] != version
                or code != pkg.digest
                or item.get("team_digest", code) != candidate.team_digest
            ):
                raise TeamError("同一团队发布记录的版本号或内容发生变化，请核对")
            title = f"同步团队技能 {pkg.name} · {version}"
        else:
            if _identity(item["team_version"]) == _identity(version):
                raise TeamError("团队版本号与本机发布记录不一致，请核对")
            action = "本地改进已获团队批准" if revised else "切换团队版本"
            title = f"{action} {pkg.name} · {item['team_version']} → {version}"
        if code != pkg.digest:
            writes.extend(
                change(rid, leaf, code, pkg.digest) for rid, leaf in item["targets"].items()
            )
    item.update(
        package=asdict(pkg),
        upstream_digest=pkg.digest,
        team_version=version,
        team_release_id=release_id,
    )
    if candidate.team_digest != pkg.digest:
        item.update(team_digest=candidate.team_digest, team_execute=candidate.executable)
    else:
        item.pop("team_digest", None)
        item.pop("team_execute", None)
    draft._attach(key, item, [rid for rid in roots if rid not in item["targets"]], state, writes)
    if state != draft.state:
        draft.preserve(candidate.path, pkg.digest)
        draft.commit(state, title, writes)


def prepare_install(
    lib: Library, snapshot, project, team_id: str, release: dict, raw: bytes, roots: list[str]
) -> Plan | None:
    """Validate the actual downloaded bundle and pin its bytes for preview, apply and undo."""
    remote = origin(team_id)
    if (
        not isinstance(release, dict)
        or release.get("state") != "published"
        or release.get("passed") is not True
        or release.get("team_id", team_id) != team_id
        or type(release.get("id")) is not int
        or not 0 < release["id"] < 2**63
        or not isinstance(roots, list)
    ):
        raise TeamError("只能安装本团队评测通过且仍已发布的版本")
    version = safe_text(release.get("version"), 64)
    if version != release["version"] or len(version.splitlines()) != 1:
        raise TeamError("团队版本号无效")
    with read_archive(raw) as archive:
        pkg = archive.package
        if (
            release.get("digest") != pkg.digest
            or release.get("slug") != pkg.slug
            or release.get("name") != pkg.name
            or release.get("description", pkg.description) != pkg.description
            or release.get("package_version", pkg.version) != pkg.version
        ):
            raise TeamError("下载内容与所选团队版本的身份或指纹不一致，请重新检查")
        local = archive.materialize()
        candidate = _TeamCandidate(
            remote, pkg.slug, archive.folder, local, pkg.digest, archive.executable
        )
        plan = prepare(
            lib, snapshot, project, "_team_release", candidate, version, release["id"], roots
        )
    if plan:
        label = "当前发布" if release.get("current") else "历史发布"
        plan.details[:0] = [f"{label}  {pkg.name} · {version}", f"内容指纹  {pkg.digest}"]
        if archive.executable:
            hint = (
                "仅保留团队权限记录，Windows 本机不设置 POSIX 执行位"
                if pkg != local
                else "仅恢复下列文件原有的 POSIX 执行位，不执行脚本"
            )
            plan.details[2:2] = [
                hint,
                *(
                    f"执行位 {bits:03o}  {name}"
                    for name, bits in sorted(archive.executable.items())
                ),
            ]
    return plan
