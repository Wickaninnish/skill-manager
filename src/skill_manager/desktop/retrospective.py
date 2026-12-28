"""Explicit, cancellable Codex reviews. Only the existing preview flow can apply edits."""

import threading

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QCheckBox, QLineEdit, QProgressBar, QStackedWidget

from skill_manager.library import review_queue
from skill_manager.library.experience import IMPROVE, ROUTE
from skill_manager.library.packages import LibraryError
from skill_manager.library.retrospective import prepare, suggested, validate_result

from .codex import find_codex
from .dialogs import text_area
from .evidence_view import EvidenceView
from .widgets import Choice, Job, Panel, button, label, line, notice


class Waiting(Panel):
    def __init__(self, parent, cancel):
        super().__init__(parent, "正在复盘", 438)
        self.cancel = cancel
        self.box.addWidget(
            label("核对 ChatGPT 登录、额度和本次运行条件，独立运行 Codex。", "muted", True)
        )
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.box.addWidget(self.progress)
        self.stop = button("取消复盘", self.reject)
        self.box.addLayout(line(None, self.stop))

    def reject(self):
        self.cancel.set()
        self.stop.setText("正在停止…")
        self.stop.setEnabled(False)


def cancellable(parent, fn):
    cancel = threading.Event()
    panel = Waiting(parent, cancel)
    job = Job(lambda: fn(cancel))
    app = QApplication.instance()
    app.aboutToQuit.connect(cancel.set)
    job.finished.connect(panel.accept, Qt.ConnectionType.QueuedConnection)
    job.start()
    try:
        panel.exec()
    finally:
        if not job.isFinished():
            cancel.set()
        job.wait()
        app.aboutToQuit.disconnect(cancel.set)
        panel.deleteLater()
    if cancel.is_set():
        return None
    if job.error:
        raise job.error
    return job.value


def annotate(panel, task):
    dlg = Panel(panel, "验收备注", 520)
    dlg.box.addWidget(label(task.title, "muted", True))
    dlg.box.addWidget(label("具体哪里做对了，或哪里需要返工？", "heading"))
    note = QLineEdit(task.note)
    note.setAccessibleName("验收备注")
    note.setMaxLength(128)
    note.setPlaceholderText("例如  只验证了源码，漏掉解压后启动安装包")
    dlg.box.addWidget(note)
    dlg.box.addWidget(
        label(
            "不改变验收结果。复盘这轮任务时会包含备注，请勿填写敏感信息。清空可删除。", "sub", True
        )
    )
    dlg.actions("保存备注")
    if dlg.exec():
        try:
            panel.store.annotate(task.key, note.text())
        except Exception as exc:
            notice(panel, "备注未保存", exc)
        panel.reload()


def preferences(panel):
    store = panel.store
    limit, used = review_queue.allowance(store)
    dlg = Panel(panel, "自动复盘", 580)
    dlg.box.addWidget(label(str(store.project), "scope", True))
    dlg.box.addWidget(
        label("平时只在本机读取任务。开启后，后台学习会在 Codex 空闲时尝试复盘。", "muted", True)
    )
    dlg.box.addWidget(label("哪些任务会发送", "heading"))
    dlg.box.addWidget(
        label(
            "只处理不同会话中重复出现问题、至少一次标记为「需返工」的可写技能。跳过团队安装的技能。每次最多 8 轮，"
            "发送任务短摘要、验收与备注、相邻疑似纠正、操作统计和技能正文节选。"
            "无法保证完全脱敏，敏感项目请保持关闭。",
            "muted",
            True,
        )
    )
    dlg.box.addWidget(
        label(
            "仅复用本机 ChatGPT 登录，不使用 API Key。会消耗 Codex 额度，可能使用账号已开通的付费额度。"
            "任务启动后即计次。结果只供审阅，不自动改文件。",
            "warn",
            True,
        )
    )
    count = Choice()
    count.setAccessibleName("每日自动复盘上限")
    count.addItems(["关闭", "每天最多 1 次", "每天最多 2 次", "每天最多 3 次"])
    count.setCurrentIndex(limit)
    dlg.box.addLayout(line(label("自动复盘"), count, None, label(f"今天已启动 {used} 次", "sub")))
    dlg.actions("保存设置")
    if not dlg.exec():
        return
    try:
        choice = count.currentIndex()
        if choice and not store.settings()["automatic"]:
            if not panel.consent(True):
                return
            store.enable(True)
        if panel.learner.job and panel.learner.job.store.scope == store.scope:
            panel.learner.stop()
        review_queue.configure(store, choice)
        panel.message = "从下次后台检查起自动复盘" if choice else "已关闭自动复盘"
    except Exception as exc:
        notice(panel, "设置未保存", exc)
    panel.reload()


class Request(Panel):
    def __init__(self, parent, packet):
        super().__init__(parent, "检查复盘材料", 760, 600)
        self.box.addWidget(
            label(
                f"{packet.proposal.kind}  ·  {len(packet.ids)} 轮已完成任务  ·  仅读取证据，不改动原会话或技能文件",
                "scope",
                True,
            )
        )
        self.box.addWidget(
            label(
                "核实 ChatGPT 登录与普通额度后才发送，不用 API Key。会消耗 Codex 额度，无法保证账户最终费用。"
                "如含敏感信息请取消，并先排除对应任务或清理来源。",
                "warn",
                True,
            )
        )
        data = packet.data
        sections = [
            ("适用任务", data["适用任务"]),
            ("技能", data["技能"]),
            ("技能描述", data.get("技能描述")),
        ]
        for sample in data["样本"]:
            lines = [sample["任务"]]
            for key, value in sample.items():
                if key not in ("序号", "人工验收", "任务") and value not in ("", []):
                    detail = "、".join(value) if isinstance(value, list) else str(value)
                    lines.append(f"{key}  {detail}")
            sections.append((f"任务 {sample['序号']}  ·  {sample['人工验收']}", "\n".join(lines)))
        sections.extend((f"正文节选  ·  第 {n} 行起", text) for n, text in packet.blocks.items())
        self.summary = EvidenceView()
        self.summary.present(sections)
        self.summary.setAccessibleName("发送前核对样本与技能节选")
        self.material = text_area(packet.prompt)
        self.material.setAccessibleName("即将发送的全部复盘材料")
        self.stack = QStackedWidget()
        self.stack.addWidget(self.summary)
        self.stack.addWidget(self.material)
        self.box.addWidget(self.stack, 1)
        self.include = QCheckBox(
            f"允许本次发送「{packet.proposal.name[:45]}」的描述和 {len(packet.blocks)} 段正文"
        )
        self.include.setVisible(packet.proposal.kind == IMPROVE)
        self.include.setToolTip(
            "在上方核对每段内容。若只想发送任务摘要，可取消并在草案中切换到「项目经验」。"
        )
        self.box.addWidget(self.include)
        self.parallel = QCheckBox("仅这一次允许与其他 Codex 任务并行")
        self.parallel.setToolTip(
            "默认检测到忙碌就暂停。勾选后本次复盘与前台共享额度，可能影响响应速度。自动复盘仍会避让。"
        )
        self.box.addWidget(self.parallel)
        self.hint = label(
            "检测到其他活动将暂停。结果保存在本项目的「Codex 复盘」，可随时清除。", "sub", True
        )
        self.parallel.toggled.connect(self.update_notice)
        self.box.addWidget(self.hint)
        self.toggle = button("查看完整提示", self.change_view, "link")
        self.actions("发送给 Codex", extra=self.toggle)
        if packet.proposal.kind == IMPROVE:
            self.action.setEnabled(False)
            self.include.toggled.connect(self.action.setEnabled)

    def update_notice(self, checked):
        self.hint.setText(
            "与前台共享额度，可能影响响应速度。结果保存在本项目，不改变自动复盘设置。"
            if checked
            else "检测到其他活动将暂停。结果保存在本项目的「Codex 复盘」，可随时清除。"
        )
        self.action.setText("确认并行复盘一次" if checked else "发送给 Codex")

    def change_view(self):
        raw = self.stack.currentIndex() == 0
        self.stack.setCurrentIndex(int(raw))
        self.toggle.setText("返回样本" if raw else "查看完整提示")


class Findings(Panel):
    def __init__(self, parent, packet, result, tasks):
        super().__init__(parent, "Codex 复盘结果", 744, 596)
        self.retry = False
        self.box.addWidget(
            label(
                "已保存至「Codex 复盘」。填入后可继续编辑，最终确认前不会修改文件。", "muted", True
            )
        )
        self.detail = EvidenceView()
        self.detail.present(sections_for(packet, result, tasks))
        self.detail.setAccessibleName("复盘依据、修改前后和验收用例")
        self.box.addWidget(self.detail, 1)
        self.actions("填入草案", extra=button("重新复盘", self.again, "link"))
        self.action.setEnabled(result["decision"] == "revise")

    def again(self):
        self.retry = True
        self.reject()


def sections_for(packet, result, tasks):
    sections = [("观察与判断", result["reason"]), ("适用任务", packet.proposal.trigger)]
    keys = {t.key: t for t in tasks}
    if result["decision"] == "revise":
        n = result["paragraph"]
        if n:
            sections.append((f"原文 · 第 {n} 行起", packet.blocks[n]))
            title = "建议替换为"
        else:
            title = "追加到 SKILL.md 末尾" if packet.proposal.kind == IMPROVE else "建议正文"
        sections.extend(
            [
                (
                    title,
                    (
                        "## " + packet.proposal.trigger + "\n\n"
                        if packet.proposal.kind == IMPROVE and not n
                        else ""
                    )
                    + result["advice"],
                ),
                (
                    "建议验收用例 · 尚未执行",
                    "\n\n".join(f"{n}. {s}" for n, s in enumerate(result["checks"], 1)),
                ),
            ]
        )
    else:
        sections.append(("", "证据不足，保留原草案。"))
    for i in result["evidence"]:
        t = keys[packet.ids[i - 1]]
        sample = packet.data["样本"][i - 1]
        text = [t.title]
        if sample["本技能证据"]:
            text.append("、".join(sample["本技能证据"]) + "  ·  " + sample["版本"])
        if sample["观察到检查"]:
            text.append("检测到操作  " + "、".join(sample["观察到检查"]))
        if t.note:
            text.append("备注  " + t.note)
        if t.followup:
            text.append("疑似纠正  " + t.followup)
        sections.append((f"引用任务 {i}  ·  {t.feedback}", "\n".join(text)))
    return sections


def review(editor, proposal, *, retry=False):
    panel = editor.panel
    if panel.learner.job:
        raise LibraryError("请等待后台任务完成或取消后再复盘。")
    store = panel.store
    tasks = store.tasks()
    digest = ""
    if proposal.kind in (IMPROVE, ROUTE):
        digest = panel.available[proposal.path][2]
    packet = prepare(proposal, tasks, digest)
    saved = review_queue.cached(store).get(proposal.key)
    panel.learner.reviewing = True
    try:
        result = None
        if not retry and saved and saved[0] == packet.fingerprint:
            try:
                result = validate_result(packet, saved[1])
            except LibraryError as exc:
                raise LibraryError(
                    "旧结果未通过安全检查。请在「Codex 复盘」选择重新复盘。"
                ) from exc
        while True:
            if result is None:
                binary = find_codex()
                if not binary:
                    raise LibraryError("未找到本机 Codex CLI。可使用「复制材料」自行复盘。")
                request = Request(editor, packet)
                if (
                    not request.exec()
                    or proposal.kind == IMPROVE
                    and not request.include.isChecked()
                ):
                    return None
                parallel = request.parallel.isChecked()
                result = cancellable(
                    editor,
                    lambda cancel: review_queue.analyze(
                        store, binary, packet, cancel, allow_busy=parallel
                    ),
                )
                if not result:
                    return None
                panel.message = "复盘已保存。核对证据、编辑草案并确认后才会写入。"
                panel.last_review = proposal.key
                panel.reload()
            dialog = Findings(editor, packet, result, tasks)
            if dialog.exec() and result["decision"] == "revise":
                editor.reviewed_packet = (packet, result)
                return suggested(packet, result)
            if not dialog.retry:
                return None
            result = None
    finally:
        panel.learner.reviewing = False
