"""Windows desktop and console-independent launcher."""

from __future__ import annotations

import argparse
import os
import sqlite3
import sys
import tempfile
import traceback
from datetime import date
from pathlib import Path

from PySide6.QtCore import QStandardPaths
from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtWidgets import QApplication

from skill_manager import __version__
from skill_manager.library.manager import Library

from .widgets import STYLES, fit_to_screen, notice
from .window import Window


def application() -> QApplication:
    application = QApplication.instance() or QApplication(["Skill Manager"])
    if application.property("skillManagerInitialized"):
        return application
    application.setApplicationName("Skill Manager")
    application.setStyle("Fusion")
    if os.name == "nt":
        if application.platformName() == "offscreen":
            for file in ("msyh.ttc", "msyhbd.ttc"):
                QFontDatabase.addApplicationFont(
                    str(Path(os.environ["SystemRoot"]) / "Fonts" / file)
                )
        application.setFont(QFont("Microsoft YaHei UI", 10))
    application.setStyleSheet(STYLES)
    application.setProperty("skillManagerInitialized", True)
    return application


def launch(
    folder: Path | None = None,
    *,
    discover: bool = True,
    tray: bool = True,
    performance: str | None = None,
    project: Path | None = None,
    evolution: bool = False,
    team: bool = False,
) -> int:
    app = application()

    def handle(kind, value, tb):
        if sys.stderr:
            traceback.print_exception(kind, value, tb)
        notice(app.activeWindow(), "未能完成操作", value)

    sys.excepthook = handle
    location = (
        folder
        or Path(
            QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppLocalDataLocation)
        )
        / "library"
    )
    home = Path.home()
    try:
        lib = Library(location, home if discover else None)
    except (ValueError, OSError, RuntimeError, sqlite3.Error) as exc:
        notice(
            None,
            "无法打开本地技能库",
            f"{location}\n{exc}\n请核对目录及访问权限。也可以通过 --data-dir 指定独立仓库。",
        )
        return 1
    if project is None:
        project = Path.cwd().resolve()
        if getattr(sys, "frozen", False) and project == Path(sys.executable).parent:
            project = home
    window = Window(lib, home, tray, project=project if discover else None)
    fit_to_screen(window)
    if team:
        window.team()
    elif performance is not None or evolution:
        window.evolution()
        if performance is not None and window.toolname == "能力进化":
            window.tool.performance(performance)
    window.show()
    return app.exec()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="启动 Skill Manager 桌面端")
    parser.add_argument("command", nargs="?", choices=["desktop"], help="打开桌面技能库（默认）")
    parser.add_argument("--version", action="version", version=f"Skill Manager {__version__}")
    parser.add_argument("--data-dir", type=Path, help="指定独立仓库目录")
    parser.add_argument(
        "--no-discovery", action="store_true", help="跳过首次目录扫描和自动 Codex 查询"
    )
    parser.add_argument("--no-tray", action="store_true", help="关闭窗口时退出程序")
    parser.add_argument("--project", type=Path, help="选中项目目录，不更改系统默认目录")
    page = parser.add_mutually_exclusive_group()
    page.add_argument("--team", action="store_true", help="打开团队技能，不自动连接服务")
    page.add_argument("--team-demo", action="store_true", help="在临时目录体验团队评测、审批和安装")
    page.add_argument("--evolution", action="store_true", help="打开能力进化，不自动授权读取历史")
    page.add_argument(
        "--skill-performance",
        metavar="YYYY-MM-DD",
        nargs="?",
        const="",
        help="打开本项目已保存的技能表现，可选本机完成日期，不自动读取历史",
    )
    parser.add_argument(
        "--self-check", action="store_true", help="在临时目录验证打包的界面和技能操作"
    )
    args = parser.parse_args(argv)
    if args.self_check:
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        return self_check()
    if args.team_demo:
        from .team_demo import show_demo

        application()
        return show_demo()
    if args.no_discovery and (args.skill_performance is not None or args.project or args.evolution):
        parser.error("指定项目或学习页时不能同时使用 --no-discovery")
    options = {}
    if args.project:
        if not args.project.is_dir():
            parser.error("请选择可访问的项目目录")
        options["project"] = args.project.resolve()
    if args.evolution:
        options["evolution"] = True
    if args.team:
        options["team"] = True
    if args.skill_performance:
        try:
            args.skill_performance = date.fromisoformat(args.skill_performance).isoformat()
        except ValueError:
            parser.error("请输入有效的完成日期 YYYY-MM-DD")
    return launch(
        args.data_dir,
        discover=not args.no_discovery,
        tray=not args.no_tray,
        performance=args.skill_performance,
        **options,
    )


def self_check() -> int:
    from PySide6.QtCore import QThreadPool

    from skill_manager.library.availability import Snapshot
    from skill_manager.library.projects import Journal, verify
    from skill_manager.library.sources import Catalog

    from .diagnosis import Diagnosis

    app = application()
    with tempfile.TemporaryDirectory(prefix="skill-manager-check-") as folder:
        tmp = Path(folder)
        lib = Library(tmp / "library")
        source, target = tmp / "sample", tmp / "platform"
        source.mkdir()
        target.mkdir()
        (source / "SKILL.md").write_text("---\nname: sample\n---\n样例", encoding="utf8")
        rid = lib.register("Sample", target)
        with Catalog(source) as catalog:
            lib.install(catalog.rows, [rid])
        window = Window(lib, tmp, False)
        window.show()
        app.processEvents()
        ok = window.grid.rowCount() == 1 and not window.grab().isNull()
        panel = Diagnosis(window)
        panel.show()
        app.processEvents()
        ok = ok and len(panel.report.units) == 1 and not panel.grab().isNull()
        panel.close()
        # Exercise the packaged code with two local manifests and no host process.
        second = tmp / ".agents" / "skills" / "alias"
        second.mkdir(parents=True)
        (second / "SKILL.md").write_text("---\nname: sample\nversion: 2\n---\n", encoding="utf8")
        first = target / "sample"
        plain = Snapshot({first: True, second: True}, "")
        rule = {first: True, second: False}
        goal = {"sample": first}
        journal = Journal(lib.folder, tmp)
        journal.save_rules(rule, {}, goal)
        applied = Snapshot(rule, "")
        window.use_project(tmp, plain, applied)
        ok = ok and QThreadPool.globalInstance().waitForDone(10000)
        app.processEvents()
        ok = (
            ok
            and len(window.groups[0]) == 2
            and len(lib.roots) == 1
            and len(window.inspector.choose_buttons) == 2
            and journal.plan() == (rule, goal)
            and not verify(plain, applied, rule, goal)
            and bool(verify(plain, plain, {}, goal))
            and not lib.inventory()[0].needs_sync()
        )
        window.close()
        lib.uninstall(lib.inventory(), [rid])
        lib.restore(lib.history()[0]["id"])
        ok = ok and lib.inventory()[0].status.get(rid) == "已同步"
        ok = ok and check_repairs(tmp, app) and check_evolution(tmp, app) and check_team(tmp, app)
        ok = ok and check_lan(tmp)
        return 0 if ok else 1


def check_lan(tmp):
    """Verify the desktop bundle contains its TLS and ASGI runtime on loopback only."""
    from skill_manager.team.lan import LanService, parse_invite
    from skill_manager.team.registry import Registry

    registry = Registry(tmp / "private team")
    owner = registry.create("临时团队", "管理员")
    member = registry.call(owner["token"], "add_member", name="成员", role="reader")
    service = LanService(registry, "127.0.0.1", 0).start()
    try:
        invitation = parse_invite(service.invite(member["token"], "临时团队", "成员"))
        client = invitation.client()
        try:
            return client.call("snapshot")["me"] == member["member"]
        finally:
            client.close()
    finally:
        service.stop()


def check_team(tmp, app):
    """Test the same four identities and a pending manual check as the walkthrough."""
    from skill_manager.team.protocol import decode_bundle

    from .team_demo import Demo
    from .team_transfer import PackageFiles

    demo = Demo(None, tmp / "walkthrough")
    try:
        demo.show()
        app.processEvents()
        candidate = demo.panel.selected
        if not candidate or candidate["waiting"] != 1 or demo.grab().isNull():
            return False
        reviewer = demo.clients["reviewer"]
        ident = candidate["id"]
        cases = reviewer.call("detail", id=ident)["cases"]
        index = next(i for i, case in enumerate(cases) if case["kind"] == "manual")
        ready = reviewer.call(
            "attest",
            id=ident,
            revision=candidate["revision"],
            index=index,
            passed=True,
            comment="演练已核对失败后停止发布、列出原因和复测的步骤。",
        )["release"]
        approved = reviewer.call(
            "review",
            id=ident,
            revision=ready["revision"],
            approve=True,
            comment="仅供打包自检。",
        )["release"]
        demo.roles.setCurrentIndex(demo.roles.findData("reader"))
        app.processEvents()
        data = demo.clients["reader"].call("download", id=ident, digest=approved["digest"])
        PackageFiles.read(decode_bundle(data["bundle"]), approved)
        return (
            demo.role == "reader"
            and any(r["id"] == ident and r["current"] for r in demo.panel.entries)
            and any(r.team_version == "1.0.0" for r in demo.lib.inventory())
        )
    finally:
        demo.reject()
        demo.deleteLater()
        app.processEvents()


def check_evolution(tmp, app):
    """Exercise the local dashboard and invoke only our bundled hook on synthetic data."""
    import json
    import subprocess
    from datetime import datetime

    from PySide6.QtCore import QThreadPool

    from skill_manager.library.availability import Snapshot
    from skill_manager.library.codex_history import convert
    from skill_manager.library.experience import RULE, Proposal, Task
    from skill_manager.library.improvements import hook_config
    from skill_manager.library.learning import Learning, location
    from skill_manager.library.retrospective import prepare, validate_result

    library = Library(tmp / "learning-library")
    project = tmp / "example project"
    project.mkdir()
    store = Learning(library.folder, project)
    prompt = "编写项目验收报告"
    tasks = [Task(str(i), str(i), 1700000000 + i, prompt, "completed") for i in range(3)]
    store.ingest(tasks, {}, {}, store.settings(), "")
    win = Window(library, tmp, False)
    win.use_project(project, Snapshot({}, ""))
    win.show()
    win.evolution()
    app.processEvents()
    ok = len(win.tool.pending) == 1 and not win.grab().isNull() and not win.learner.job
    candidate = win.tool.pending[0]
    packet = prepare(candidate, store.tasks())
    result = dict(
        decision="revise",
        reason="三轮工作有相同的交付要求",
        evidence=[1],
        paragraph=0,
        advice="先核对交付范围",
        checks=["范围缺失时应询问"],
    )
    ok = ok and validate_result(packet, json.dumps(result)) == result
    win.tool.show_tasks(candidate.tasks)
    win.tool.grid.setCurrentCell(1, 1)
    selected = win.tool.selected.key
    win.tool.reload()
    ok = ok and len(win.tool.entries) == 3 and win.tool.selected.key == selected
    win.tool.return_to_source()
    ok = ok and win.tool.selected.key == candidate.key
    path = project / "skills" / "check"
    known = {location(path): ("check", "", "")}
    turn = dict(id="finished", status="completed", completedAt=1700100000)
    items = [
        dict(type="userMessage", content=[dict(type="text", text="检查发布包")]),
        dict(
            type="commandExecution",
            id="check",
            command=f"""pwsh -Command "git status; Get-Content '{path / "SKILL.md"}' -First 80" """,
            status="completed",
            exitCode=0,
            aggregatedOutput="---\nname: check\n---\n# Instructions",
        ),
    ]
    task = convert("sample", turn, items, known, project)
    store.ingest([task], {}, known, store.settings(), "")
    win.tool.reload()
    win.tool.performance(
        datetime.fromtimestamp(task.stamp).date().isoformat(),
        skill_name="check",
        source_paths={path},
    )
    ok = ok and len(win.tool.entries) == 1 and len(win.tool.visible_tasks) == 1
    win.close()
    app.processEvents()
    if not ok or not QThreadPool.globalInstance().waitForDone(10000):
        return False
    rule = store.decide(Proposal(RULE, prompt, "核实测试结果", "", []), "已采用")
    args = json.loads(hook_config(store))["hooks"]["UserPromptSubmit"][0]["hooks"][0]["command"]
    if os.name != "nt":
        import shlex

        args = shlex.split(args)
    event = {"cwd": str(project), "prompt": prompt, "hook_event_name": "UserPromptSubmit"}

    def run_hook(request=prompt):
        return subprocess.run(
            args,
            cwd=project,
            capture_output=True,
            timeout=10,
            input=json.dumps({**event, "prompt": request}).encode(),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )

    proc = run_hook()
    declined = run_hook("请勿" + prompt)
    store.retire(rule)
    inactive = run_hook()
    return (
        proc.returncode == 0
        and all(p.returncode == 0 and not p.stdout and not p.stderr for p in (declined, inactive))
        and "核实测试结果" in json.loads(proc.stdout)["hookSpecificOutput"]["additionalContext"]
    )


def check_repairs(tmp, app):
    """Exercise the frozen health UI, file read-back and undo in a second disposable library."""
    from PySide6.QtCore import QThreadPool

    from skill_manager.library.projects import Journal
    from skill_manager.library.validation import prepare, receipt

    from .diagnosis import CHANGES, FIXABLE

    lib = Library(tmp / "health-library")
    for root in (tmp / "local", tmp / "other"):
        folder = root / "review"
        folder.mkdir(parents=True)
        (folder / "SKILL.md").write_text(
            "---\nname: review\ndescription: review\n---\n[a](a.md)\n[b](b.md)", encoding="utf8"
        )
        lib.register(root.name, root)
    for name in ("a.md", "b.md"):
        (tmp / "other/review" / name).write_text(name, encoding="utf8")
    window = Window(lib, tmp, False)
    window.show()
    window.diagnostics()
    panel = window.tool
    panel.switch(FIXABLE)
    panel.select_all.click()
    app.processEvents()
    requests = [
        (panel.report.units[c.ids[0]], c.candidates[0], c.primary.missing) for c in panel.selected()
    ]
    if len(requests) != 2 or not panel.bulk_repair.isEnabled():
        return False
    plan = prepare(lib, window.snapshot, None, "repair_many", requests)
    actual = plan.apply(lib, window.snapshot, None)
    result = receipt(plan, actual)
    Journal(lib.folder, lib.folder).record(result)
    window.verification_ready.emit(None, actual, result, False)
    app.processEvents()
    ok = (
        panel.mode == CHANGES
        and "已修复 2 / 2" in panel.verdict.text()
        and not window.grab().isNull()
        and len(lib.history()) == 1
    )
    window.close()
    ok = ok and QThreadPool.globalInstance().waitForDone(10000)
    app.processEvents()
    lib.restore(lib.history()[0]["id"])
    return ok and not any((tmp / "local/review" / name).exists() for name in ("a.md", "b.md"))
