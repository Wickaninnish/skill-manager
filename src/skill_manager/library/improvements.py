"""Human-approved changes use the same checked transactions as ordinary skill management."""

import json
import os
import re
import subprocess
import sys
import tempfile
import uuid
from contextlib import suppress
from copy import deepcopy
from dataclasses import asdict
from pathlib import Path

import yaml

from .. import context_hook
from .data_path import learning_database
from .experience import CREATE, IMPROVE, ROUTE, RULE, SECRET
from .learning import location
from .packages import LibraryError, component, copy_package, inspect, key_for, linked
from .paths import long_path
from .retrospective import substitute
from .storage import change, destination, signature


def reviewed(proposal):
    if proposal.replace_line and (proposal.kind != IMPROVE or not proposal.base_digest):
        raise LibraryError("替换段落必须关联已复盘的原技能")
    if proposal.kind not in (RULE, ROUTE, CREATE, IMPROVE):
        raise LibraryError("未知改进类型")
    if not 3 <= len(proposal.trigger.strip()) <= 128:
        raise LibraryError("请用 3 到 128 个字符描述适用任务")
    if (
        "\n" in proposal.trigger
        or "\r" in proposal.trigger
        or re.search(
            r"[\x00-\x08\x0b\x0c\x0e-\x1f\u202a-\u202e\u2066-\u2069]",
            proposal.trigger + proposal.advice,
        )
    ):
        raise LibraryError("请移除不可见的控制字符，适用任务限一行")
    if not 4 <= len(proposal.advice.strip()) <= (250 if proposal.kind in (ROUTE, RULE) else 4000):
        raise LibraryError("请填写可复用的具体做法。提示限 250 字，技能正文限 4000 字。")
    if SECRET.search(proposal.trigger + " " + proposal.advice):
        raise LibraryError("内容疑似包含敏感信息，请移除后再预览")
    if proposal.kind == CREATE:
        if (
            not re.fullmatch(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*", proposal.name)
            or len(proposal.name) > 64
        ):
            raise LibraryError(
                "技能名须以小写字母开头，可含小写字母、数字和单个连字符，最长 64 字符"
            )
        component(proposal.name)


def plan_skill(draft, proposal, row, roots):
    reviewed(proposal)
    current = draft.inventory()
    state = deepcopy(draft.state)
    writes = []
    with tempfile.TemporaryDirectory(dir=draft.folder) as tmp:
        if proposal.kind == CREATE:
            if any(r.pkg.name.casefold() == proposal.name for r in current):
                raise LibraryError("已有同名技能。请先比较来源或选择优化已有技能")
            folder = Path(tmp) / proposal.name
            folder.mkdir()
            header = yaml.safe_dump(
                {"name": proposal.name, "description": proposal.trigger, "version": "1.0"},
                allow_unicode=True,
                sort_keys=False,
            )
            body = "---\n" + header + "---\n\n" + proposal.advice.strip() + "\n"
            (folder / "SKILL.md").write_text(body, encoding="utf8")
            pkg = inspect(folder)
            key = key_for("local-draft", proposal.name)
            if key in state["items"]:
                raise LibraryError("此技能已经创建")
            item = dict(package=asdict(pkg), origin="", subdir=".", targets={})
            state["items"][key] = item
            draft._attach(key, item, roots, state, writes)
            preview = body
            if proposal.review_checks:
                preview += "\n建议验收（未运行，不写入文件）\n" + "\n".join(proposal.review_checks)
        elif proposal.kind == IMPROVE:
            if not row or row.readonly or row.observed or not row.pkg.digest:
                raise LibraryError("只读或未登记来源不能直接修改，请另建技能")
            actual = next((r for r in current if r.key == row.key), None)
            if (
                not actual
                or actual.readonly
                or actual.pkg.digest != row.pkg.digest
                or (proposal.base_digest and actual.pkg.digest != proposal.base_digest)
                or actual.targets != row.targets
                or actual.pkg.name != proposal.name
                or proposal.path
                not in {
                    location(Path(draft.roots[r]["path"]) / leaf)
                    for r, leaf in actual.targets.items()
                }
            ):
                raise LibraryError("目标来源已变化，请刷新后重选")
            for rid, leaf in actual.targets.items():
                root = draft.roots[rid]
                if signature(destination(root, leaf)) != actual.pkg.digest:
                    raise LibraryError("已有本地修改或缺失，请先核对同步状态")
            folder = Path(tmp) / component(actual.pkg.slug)
            copy_package(actual.folder, folder, actual.pkg.digest)
            # Always show the exact edited block, even if a whole-file diff is truncated.
            doc = folder / "SKILL.md"
            if proposal.replace_line:
                body, before = substitute(
                    doc.read_bytes().decode("utf8"), proposal.replace_line, proposal.advice
                )
                doc.write_bytes(body.encode("utf8"))
                preview = (
                    f"替换 SKILL.md 第 {proposal.replace_line} 行起的一段正文"
                    f"\n\n原文\n{before}\n\n改为\n{proposal.advice.strip()}"
                )
            else:
                appended = f"\n\n## {proposal.trigger.strip()}\n\n{proposal.advice.strip()}\n"
                with doc.open("ab") as stream:
                    stream.write(appended.encode())
                preview = "仅在 SKILL.md 末尾追加以下内容" + appended
            if proposal.review_checks:
                preview += "\n\n建议验收（未运行，不写入文件）\n" + "\n".join(
                    proposal.review_checks
                )
            pkg = inspect(folder)
            if pkg.name != actual.pkg.name:
                raise LibraryError("技能身份无法核实")
            if actual.managed:
                state["items"][actual.key]["package"] = asdict(pkg)
            writes = [
                change(k, leaf, actual.pkg.digest, pkg.digest) for k, leaf in actual.targets.items()
            ]
        else:
            raise LibraryError("请选择技能草案")
        if proposal.review_summary:
            preview += "\n\nCodex 复盘依据（不写入文件）\n" + proposal.review_summary
        draft.preserve(folder, pkg.digest)
    draft.commit(state, proposal.kind + " · " + proposal.name, writes)
    return preview


def _hook_program():
    if getattr(sys, "frozen", False):
        return [Path(sys.executable).parent / "SkillManagerHook" / "SkillManagerHook.exe"]
    python = Path(sys.executable)
    if python.name.casefold() == "pythonw.exe":
        python = python.with_name("python.exe")
    return [python, "-I", Path(context_hook.__file__).resolve()]


def validate_hook_runtime(store):
    """Require a working local installation only when creating the configuration."""
    for part in _hook_program():
        if isinstance(part, Path) and not long_path(part).is_file():
            raise LibraryError(f"找不到提示程序，请检查安装目录。\n{part}")
    database = learning_database(store.path)
    if not long_path(database).is_file() or linked(database) or database.resolve() != database:
        raise LibraryError("学习数据库缺失或已重定向，请检查仓库位置")


# Codex counts Windows PowerShell and the packaged runner's cold start against
# this budget. A local observation may have been written before stdout arrives.
HOOK_TIMEOUT_SECONDS = 8 if os.name == "nt" else 2


def hook_config(store, usage=False, *, match_existing=True):
    database = learning_database(store.path)
    current = _hook_text(database, store.scope, usage)
    if not match_existing:
        return current
    # Older releases used a two-second budget, sometimes the logical MSIX path
    # or no PowerShell call operator. Only accept their exact bytes for removal.
    path = long_path(hook_target(store))
    if path.is_file():
        original = path.lstat()
        if _matches(path, original, current.encode("utf8")):
            return current
        for source in dict.fromkeys((database, store.path)):
            for legacy in (False, True):
                old = _hook_text(source, store.scope, usage, legacy=legacy, timeout=2)
                if old != current and _matches(path, original, old.encode("utf8")):
                    return old
    return current


def hook_argv(database, scope):
    """Arguments for a direct subprocess invocation without a command interpreter."""
    return [*map(str, _hook_program()), str(database), scope]


def _hook_text(database, scope, usage, *, legacy=False, timeout=HOOK_TIMEOUT_SECONDS):
    # Exact byte comparisons must still work if the runner has gone missing.
    args = hook_argv(database, scope)
    if any(
        re.search(r"""[\x00-\x1f"'&|<>%$!^;()`\u2018-\u201f\u2028\u2029]""", arg) for arg in args
    ):
        raise LibraryError("当前路径包含命令特殊字符，无法安全生成提示配置。仍可使用手动试匹配。")
    command = subprocess.list2cmdline(args)
    # Codex on Windows passes this string to PowerShell. A quoted executable
    # is a string expression unless invoked with the call operator.
    if os.name == "nt" and command.startswith('"') and not legacy:
        command = "& " + command
    handler = dict(type="command", command=command, timeout=timeout)
    hooks = {"UserPromptSubmit": [{"hooks": [handler]}]}
    if usage:
        hooks["PostModelRequest"] = [{"hooks": [{**handler, "async": True}]}]
    return json.dumps({"hooks": hooks}, ensure_ascii=False, indent=2)


def hook_target(store):
    base = store.project / ".codex"
    path = base / "hooks.json"
    home = Path.home().resolve()
    global_config = Path(os.environ.get("CODEX_HOME") or home / ".codex").resolve()
    if (
        not long_path(store.project).is_dir()
        or location(store.project) != store.scope
        or store.project == home
        or store.project.parent == store.project
        or linked(base)
        or linked(path)
        or base.resolve() != base
        or base == global_config
    ):
        raise LibraryError("仅可在独立的普通项目目录中设置提示。不会写入全局或重定向目录。")
    return path


def _check_parent(store, path, original):
    if long_path(hook_target(store)) != path or not os.path.samestat(original, path.parent.stat()):
        raise LibraryError("项目配置目录已变化，请重新检查")


def _matches(path, original, data):
    if linked(path) or not path.is_file():
        return False
    with path.open("rb") as source:
        info = os.fstat(source.fileno())
        return (
            os.path.samestat(original, info)
            and info.st_size == len(data)
            and source.read(len(data) + 1) == data
        )


def _publish(source, path):
    # Windows rename fails if another writer won the destination. POSIX rename
    # overwrites, so use a same-directory exclusive link on that platform.
    if os.name == "nt":
        source.rename(path)
    else:
        os.link(source, path, follow_symlinks=False)
        source.unlink()


def change_hook(store, content, *, remove=False):
    if not any(
        content == hook_config(store, usage, match_existing=remove) for usage in (False, True)
    ):
        raise LibraryError("程序路径已变化，请重新预览")
    if not remove:
        validate_hook_runtime(store)
    path = long_path(hook_target(store))
    temporary = long_path(path.with_name(f".sm-hooks-{uuid.uuid4().hex}.tmp"))
    data = content.encode("utf8")
    if remove:
        if not path.is_file():
            raise LibraryError("配置缺失或已变化，请重新检查")
        parent = path.parent.stat()
        original = path.lstat()
        if not _matches(path, original, data):
            raise LibraryError("配置已变化，无法自动移除。请保留并手动检查。")
        _check_parent(store, path, parent)
        if temporary.exists() or linked(temporary):
            raise LibraryError("临时位置已被占用，请重试")
        path.rename(temporary)
        try:
            # A user can save between the initial comparison and the rename.
            _check_parent(store, path, parent)
            if path.exists() or not _matches(temporary, original, data):
                raise LibraryError("移除期间配置已变化，请重新检查")
            temporary.unlink()
        except BaseException as exc:
            try:
                _check_parent(store, path, parent)
                _publish(temporary, path)
            except (OSError, ValueError) as recovery:
                raise LibraryError(
                    f"配置已变化，未覆盖现有文件。请检查保留的原件。\n{temporary}\n{recovery}"
                ) from exc
            raise
        return

    created = False
    try:
        path.parent.mkdir()
        created = True
    except FileExistsError:
        if not path.parent.is_dir():
            raise
    parent = path.parent.stat()
    original = None
    try:
        _check_parent(store, path, parent)
        if path.exists():
            raise FileExistsError(f"已有配置，已保留原件。\n{path}")
        with temporary.open("xb") as target:
            original = os.fstat(target.fileno())
            target.write(data)
            target.flush()
            os.fsync(target.fileno())
        _check_parent(store, path, parent)
        if not _matches(temporary, original, data):
            raise LibraryError("提示配置写入不完整，未发布")
        validate_hook_runtime(store)
        if not any(
            content == hook_config(store, usage, match_existing=False) for usage in (False, True)
        ):
            raise LibraryError("学习库或程序路径已变化，请重新预览")
        _publish(temporary, path)
    finally:
        if original and temporary.exists() and os.path.samestat(original, temporary.lstat()):
            temporary.unlink()
        if created and not path.exists():
            with suppress(OSError):
                if os.path.samestat(parent, path.parent.lstat()):
                    path.parent.rmdir()
