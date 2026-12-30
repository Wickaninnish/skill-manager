"""The connected team's catalog, publication queue and administrative views."""

from html import escape

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QFrame, QLabel, QSizePolicy, QSplitter, QVBoxLayout, QWidget

from skill_manager.team.client import LocalClient
from skill_manager.team.lan import LanClient
from skill_manager.team.protocol import ROLES, TeamError

from . import team_jobs, team_lan
from .evidence_view import EvidenceView
from .library_view import RowSteps, SourceName, density_button, set_row_height
from .team_admin import CAPABILITIES, Credential, MemberEditor, access
from .team_dialogs import ReleaseDetails, assessment, state, when
from .widgets import (
    AMBER,
    INK,
    MUTED,
    TEAL,
    Choice,
    EmptyMessage,
    Panel,
    Search,
    button,
    cell,
    confirm,
    label,
    line,
    run_busy,
    table,
)

CATALOG, PENDING, OWN, MEMBERS, AUDIT, HISTORY = (
    "技能库",
    "待审批",
    "我的提交",
    "成员与权限",
    "审计记录",
    "版本历史",
)
AUDIT_NAMES = {
    "create": "创建团队",
    "recover_admin": "找回管理权限",
    "restore": "恢复团队备份",
    "add_member": "添加成员",
    "member": "修改成员权限",
    "rotate": "轮换令牌",
    "submit": "提交版本",
    "review": "审批版本",
    "withdraw": "撤回提交",
    "retire": "下架版本",
    "promote": "切换当前版",
    "evaluate": "重新评测",
    "attest": "人工验收",
    "suite": "修改评测用例",
    "approve": "批准发布",
    "reject": "驳回",
    "download": "下载版本",
    "inspect": "预览内容",
}


def audit_name(event):
    return AUDIT_NAMES.get(event["action"], event["action"])


def caption(text, kind=""):
    widget = label(text, kind)
    widget.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
    return widget


class TeamHeading(QLabel):
    """Keep the full identity available when a pane or a team name is narrow."""

    def __init__(self):
        super().__init__()
        self.setObjectName("heading")
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

    def display(self, text):
        self.setAccessibleName(text)
        self.setToolTip(escape(text))
        self.fit()

    def fit(self):
        self.setText(
            self.fontMetrics().elidedText(
                self.accessibleName(), Qt.TextElideMode.ElideMiddle, self.width()
            )
        )

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit()


class TeamPanel(Panel):
    disconnect_requested = Signal()

    def __init__(self, window, client, snapshot):
        super().__init__(window, "团队技能", 1080, 720)
        self.host, self.client = window, client
        self.snapshot = snapshot
        self.busy = self.writing = self.closed = self.stale = False
        self.mode = CATALOG
        self.previous = None
        self.selection = {}
        self.entries = []
        self.selected = None
        self.paged = []
        self.before = 0
        self.slug = ""
        self.box.setSpacing(10)
        self.box.setContentsMargins(22, 20, 22, 15)
        self.box.removeWidget(self.headline)
        self.team_name = TeamHeading()
        self.sharing = None if getattr(window, "walkthrough", False) else team_lan.session(window)
        self.manage = button("局域网共享", self.manage_host, "", "platform")
        if self.sharing:
            self.sharing.changed.connect(self.host_changed)
        self.refresh_button = button("刷新", self.reload, "", "sync")
        self.submit = button("提交版本", lambda: window.team_submit(self), "primary", "upload")
        self.add = button("添加成员", self.add_member, "primary", "plus")
        header = line(
            self.headline, self.team_name, self.manage, self.refresh_button, self.submit, self.add
        )
        header.setStretch(1, 1)
        self.box.addLayout(header)
        self.account = label("", "badge")
        self.scope = caption("", "sub")
        self.scope.setWordWrap(True)
        context = line(self.account, self.scope)
        context.setStretch(1, 1)
        self.box.addLayout(context)

        self.content = QWidget()
        area = QVBoxLayout(self.content)
        area.setContentsMargins(0, 0, 0, 0)
        area.setSpacing(10)
        self.tabs = {}
        for name in (CATALOG, PENDING, OWN, MEMBERS, AUDIT):
            tab = button(name, lambda key=name: self.switch(key), "tab")
            tab.setCheckable(True)
            self.tabs[name] = tab
        views = line(*self.tabs.values(), None)
        views.setSpacing(3)
        area.addLayout(views)
        self.back = button("返回列表", self.back_to_list, "link")
        self.query = Search()
        self.query.textChanged.connect(self.render)
        self.filter = Choice()
        self.filter.addItems(["全部技能", "本机未安装", "本机版本不同", "暂无当前版"])
        self.filter.setAccessibleName("按安装及发布状态筛选")
        self.filter.currentIndexChanged.connect(self.render)
        self.more = button("加载更早记录", self.next_page, "link")
        self.reset_search = button("", self.reset_results, "reset", "reset")
        self.reset_search.setToolTip("清除搜索和筛选条件")
        self.reset_search.setAccessibleName(self.reset_search.toolTip())
        self.query.setMinimumWidth(100)
        self.query.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.filter.setProperty("filterBox", True)
        tools = line(self.back, self.query, self.filter, self.reset_search, self.more)
        tools.setStretch(1, 1)
        area.addLayout(tools)
        self.split = QSplitter(Qt.Orientation.Horizontal)
        self.grid = table(["技能", "团队版本", "本机"], [0, 90, 96], 49)
        self.grid.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.grid.setTabKeyNavigation(False)
        self.grid.setMinimumWidth(312)
        self.query.bind_results(self.grid)
        self.density_toggle = density_button(
            self, window, lambda dense: set_row_height(self.grid, 38 if dense else 49)
        )
        tools.addWidget(self.density_toggle)
        self.grid.setItemDelegateForColumn(0, SourceName(self.grid))
        self.grid.currentCellChanged.connect(self.select)
        self.grid.cellDoubleClicked.connect(self.open_selected)
        for key in ("Return", "Enter"):
            shortcut = QShortcut(QKeySequence(key), self.grid)
            shortcut.setContext(Qt.ShortcutContext.WidgetShortcut)
            shortcut.activated.connect(self.open_selected)
        self.split.addWidget(self.grid)
        detail = QFrame()
        detail.setObjectName("evidence")
        detail.setMinimumWidth(302)
        details = QVBoxLayout(detail)
        details.setContentsMargins(13, 10, 13, 12)
        details.setSpacing(6)
        self.title = TeamHeading()
        self.details = EvidenceView()
        self.details.setAccessibleName("团队条目详情")
        self.steps = RowSteps(self.grid, "条记录")
        title_row = line(self.title, self.steps)
        title_row.setStretch(0, 1)
        details.addLayout(title_row)
        details.addWidget(self.details, 1)
        self.preview = button("预览内容", self.inspect, "link", "file")
        self.versions = button("版本历史", self.history, "link", "history")
        self.details_button = button("版本详情", self.open_selected)
        self.install = button("安装到本机", self.install_selected, "primary", "download")
        self.edit = button("修改权限", self.edit_member)
        self.rotate = button("轮换令牌", self.rotate_member)
        self.links = QWidget()
        links = line(self.preview, None, self.versions)
        links.setContentsMargins(0, 0, 0, 0)
        self.links.setLayout(links)
        details.addWidget(self.links)
        details.addLayout(line(self.details_button, self.install, self.edit, self.rotate))
        self.split.addWidget(detail)
        self.split.setChildrenCollapsible(False)
        self.split.setHandleWidth(14)
        self.split.handle(1).setToolTip("拖动调整详情栏宽度")
        self.split.setSizes([550, 370])
        area.addWidget(self.split, 1)
        self.empty = EmptyMessage("team")
        area.addWidget(self.empty, 1)
        self.box.addWidget(self.content, 1)

        self.status = caption("", "sub")
        self.status.setWordWrap(True)
        self.disconnect_button = button("退出登录", self.disconnect_requested.emit, "link")
        self.close_button = button("返回技能库", self.reject, "quiet")
        foot = line(self.status, self.disconnect_button, self.close_button)
        foot.setStretch(0, 1)
        self.box.addLayout(foot)
        self.install_snapshot(snapshot)

    @property
    def me(self):
        return self.snapshot["me"]

    @property
    def host_admin(self):
        return (
            self.sharing is not None
            and not self.stale
            and isinstance(self.client, LocalClient)
            and self.me["role"] == "admin"
            and (not self.sharing.running or self.sharing.folder == self.client.folder)
        )

    @property
    def inviting(self):
        return self.host_admin and self.sharing.running

    def host_changed(self):
        if not self.closed and not self.stale:
            self.render()
            if self.sharing.running:
                self.note("正在共享本机团队。退出登录或收起至托盘仍会继续共享。")
            else:
                self.note("本机已停止共享。成员已安装的技能不受影响。")

    def manage_host(self):
        dialog = team_lan.Sharing(self, self.sharing, self.client if self.host_admin else None)
        if dialog.exec() and self.inviting:
            self.switch(MEMBERS)
            self.note("点「邀请成员」新建身份。已有成员请选中后点「重新邀请」。")
        dialog.deleteLater()

    def note(self, text, error=False):
        self.status.setObjectName("risk" if error else "sub")
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)
        self.status.setText(text if len(text) <= 95 else text[:94] + "…")
        self.status.setToolTip(escape(text))
        self.status.setAccessibleName(text)

    def can_discard(self):
        if self.writing:
            self.note("正在提交变更，请等待团队服务返回结果。")
        return not self.writing

    def shutdown(self):
        self.closed = True

    def reject(self):
        if self.can_discard():
            super().reject()

    def set_busy(self, busy, writing=False):
        self.busy = busy
        self.writing = busy and writing
        self.content.setEnabled(not busy and not self.stale)
        self.refresh_button.setEnabled(not busy)
        self.manage.setEnabled(not busy)
        self.add.setEnabled(not busy and not self.stale)
        self.submit.setEnabled(not busy and not self.stale)
        self.disconnect_button.setEnabled(not self.writing)
        self.close_button.setEnabled(not self.writing)

    def request(self, operation, fields, done, *, writing=False, message=""):
        if self.closed or self.busy or (self.stale and operation != "snapshot"):
            return
        self.set_busy(True, writing)
        self.note(message or ("正在提交变更…" if writing else "正在读取团队数据…"))
        client = self.client

        def failed(exc):
            if self.closed:
                return
            code = getattr(exc, "status", None)
            self.stale = writing or operation == "snapshot" or code in (401, 403, 404, 409)
            self.set_busy(False)
            if code in (401, 403, 404):
                self.entries.clear()
                self.paged.clear()
                self.selected = None
                self.grid.setRowCount(0)
                self.details.clear()
                self.scope.setText("请刷新团队信息，重新核对当前权限。")
                self.scope.setToolTip("")
                self.submit.hide()
                self.add.hide()
                for tab in self.tabs.values():
                    tab.hide()
                self.split.hide()
                self.empty.display("登录或访问权限已变化", "请刷新权限或退出后重新登录。")
                self.empty.show()
            reason = str(exc) if isinstance(exc, TeamError) else "团队请求未完成。"
            action = "请先刷新，核对结果后再操作。" if self.stale else "请稍后重试。"
            self.note(reason + "  " + action, True)

        def success(result):
            if self.closed:
                return
            self.set_busy(False)
            try:
                if result["team_id"] != self.snapshot["team"]["id"]:
                    raise TeamError("连接的团队已变化，请重新登录。", 401)
                done(result)
            except (TeamError, ValueError, KeyError, TypeError, IndexError) as exc:
                failed(exc)

        team_jobs.run(self, lambda: client.call(operation, **fields), success, failed)

    def reload(self, focus_id=None, message=""):
        self.request(
            "snapshot",
            {},
            lambda data: self.install_snapshot(data, focus_id, message),
            message=(message + "  " if message else "") + "正在刷新团队数据…",
        )

    def install_snapshot(self, snapshot, focus_id=None, message=""):
        if (
            snapshot["team"]["id"] != self.snapshot["team"]["id"]
            or snapshot["me"]["id"] != self.me["id"]
        ):
            raise TeamError("连接的团队或账号已变化。", 401)
        self.snapshot = snapshot
        role = self.me["role"]
        mine = self.me["id"]
        self.stale = False
        self.set_busy(False)
        self.team_name.display(snapshot["team"]["name"])
        member = self.me["name"]
        self.account.setText(
            self.account.fontMetrics().elidedText(member, Qt.TextElideMode.ElideRight, 134)
            + "   ·   "
            + ROLES[role]
        )
        self.account.setToolTip(escape(member))
        self.account.setAccessibleName(f"{member}，{ROLES[role]}")
        self.scope.setText(CAPABILITIES[role])
        self.scope.setToolTip(escape(CAPABILITIES[role]))
        self.releases = snapshot["releases"]
        self.submissions = [r for r in self.releases if r["author_id"] == mine]
        self.pending = sorted(
            (r for r in self.releases if r["state"] == "pending"),
            key=lambda r: r["author_id"] == mine,
        )
        self.subjects = {f"版本 #{r['id']}": f"{r['name']}  {r['version']}" for r in self.releases}
        self.subjects.update({f"成员 #{m['id']}": m["name"] for m in snapshot["members"]})
        catalog = {}
        for r in self.releases:
            if r["current"] or r["slug"] not in catalog:
                catalog[r["slug"]] = r
        self.catalog = sorted(
            catalog.values(), key=lambda r: (not r["current"], r["name"].casefold())
        )
        self.paged.clear()
        self.before = 0
        self.allowed = {CATALOG}
        if role in ("reviewer", "admin"):
            self.allowed.add(PENDING)
        if role in ("admin", "publisher") or self.submissions:
            self.allowed.add(OWN)
        if role == "admin":
            self.allowed.update((MEMBERS, AUDIT))
        self.tabs[CATALOG].setText(f"{CATALOG}  {len(self.catalog)}")
        self.tabs[PENDING].setText(f"{PENDING}  {len(self.pending)}")
        for name, tab in self.tabs.items():
            tab.setVisible(len(self.allowed) > 1 and name in self.allowed)
        target = next((r for r in self.releases if r["id"] == focus_id), None)
        if target:
            if target["state"] == "pending":
                self.mode = PENDING if PENDING in self.allowed else OWN
            elif target["current"]:
                self.mode = CATALOG
            else:
                self.mode, self.slug = HISTORY, target["slug"]
                self.previous = (CATALOG, "", 0)
            self.selection[self.mode] = focus_id
            self.clear_search()
        if (
            self.mode == HISTORY
            and self.slug not in catalog
            or (self.mode != HISTORY and self.mode not in self.allowed)
        ):
            self.mode = CATALOG
            self.clear_search()
        self.render()
        if self.mode in (HISTORY, AUDIT):
            self.page(message=message)
        else:
            self.note(
                message
                or (
                    "已登录本机团队。要邀请其他电脑加入，请点「局域网共享」。"
                    if self.host_admin and not self.inviting
                    else "已连接团队。仅在确认安装后写入本机技能库。"
                )
            )

    def clear_search(self, text="", index=0):
        self.query.blockSignals(True)
        self.filter.blockSignals(True)
        self.query.setText(text)
        self.filter.setCurrentIndex(index)
        self.query.blockSignals(False)
        self.filter.blockSignals(False)

    def reset_results(self):
        self.clear_search()
        self.render()
        self.query.setFocus()

    def switch(self, mode):
        if self.busy or mode not in self.allowed or self.stale:
            return
        self.mode = mode
        self.clear_search()
        self.before = 0
        self.paged = []
        self.render()
        if mode == AUDIT:
            self.page()
        else:
            self.note("选择一项查看详情。按 Ctrl + K 搜索，按 F5 刷新。")

    def history(self):
        self.previous = self.mode, self.query.text(), self.filter.currentIndex()
        self.slug = self.selected["slug"]
        self.selection[HISTORY] = self.selected["id"]
        self.mode = HISTORY
        self.paged = []
        self.before = 0
        self.clear_search()
        self.render()
        self.page()

    def back_to_list(self):
        mode, text, index = self.previous
        self.switch(mode if mode in self.allowed else CATALOG)
        self.clear_search(text, index)
        self.render()

    def next_page(self):
        self.page(self.before)

    def page(self, before=0, message=""):
        records = self.mode == AUDIT
        op = "audit" if records else "history"
        args = {"before": before}
        if not records:
            args["slug"] = self.slug

        def loaded(data):
            rows = data["audit" if records else "releases"]
            if not records and any(r["slug"] != self.slug for r in rows):
                raise TeamError("历史版本与所选技能不匹配。", 409)
            if not before:
                self.paged = []
            seen = {r["id"] for r in self.paged}
            self.paged.extend(r for r in rows if r["id"] not in seen)
            self.before = data["next_before"]
            self.render()
            hint = "可加载更早的记录。" if self.before else "已到最早记录。"
            self.note(message or f"已加载 {len(self.paged)} 条。{hint}")

        self.request(op, args, loaded)

    def local(self, release):
        row = self.installed.get(release["slug"])
        if not row:
            return "未安装"
        if row.needs_sync():
            return "副本待核对"
        if row.team_release_id != release["id"]:
            return "版本不同"
        item = self.host.lib.state["items"].get(row.key, {})
        remote = item.get("team_digest", row.pkg.digest)
        if remote != release["digest"] or (
            item.get("team_digest") and row.pkg.digest != item.get("upstream_digest")
        ):
            return "内容不同"
        return "已安装" if row.targets else "仅仓库"

    def items(self):
        if self.mode == MEMBERS:
            for m in self.snapshot["members"]:
                name = m["name"] + ("（我）" if m["id"] == self.me["id"] else "")
                yield (name, ROLES[m["role"]], access(m)), m, ""
            return
        if self.mode == AUDIT:
            for event in self.paged:
                subject = event["subject"]
                title = self.subjects.get(subject, subject)
                yield (
                    (audit_name(event) + "  ·  " + title, event["actor"], when(event["at"])[5:]),
                    event,
                    subject + " " + event["detail"],
                )
            return
        group = {
            CATALOG: self.catalog,
            PENDING: self.pending,
            OWN: self.submissions,
            HISTORY: self.paged,
        }
        for r in group[self.mode]:
            third = state(r)
            if self.mode == CATALOG:
                local = self.local(r)
                kind = self.filter.currentIndex()
                if kind and not (
                    (kind == 1 and r["current"] and local == "未安装")
                    or (
                        kind == 2
                        and r["current"]
                        and local in ("版本不同", "内容不同", "副本待核对")
                    )
                    or (kind == 3 and not r["current"])
                ):
                    continue
                third = local if r["current"] else third
            elif self.mode == PENDING:
                third = assessment(r)
            extra = " ".join([r["slug"], r["author"], r["description"], r["notes"], state(r)])
            name = r["name"]
            if self.mode == PENDING and r["author_id"] == self.me["id"]:
                name += "（我提交）"
            fields = (
                (r["version"], r["author"], third)
                if self.mode == HISTORY
                else (name, r["version"], third)
            )
            yield fields, r, extra

    def render(self, *_):
        from skill_manager.team.integration import origin

        team = origin(self.snapshot["team"]["id"])
        self.installed = {row.pkg.slug: row for row in self.host.rows if row.origin == team}
        mode = self.mode
        self.headline.setText(HISTORY if mode == HISTORY else "团队技能")
        self.headline.setToolTip(self.headline.text())
        self.headline.setAccessibleName(self.headline.text())
        for name, tab in self.tabs.items():
            tab.setChecked(mode == name)
        hosted = self.sharing is not None and self.sharing.running
        self.manage.setVisible(hosted or self.host_admin)
        self.manage.setText("共享中" if hosted else "局域网共享")
        self.manage.setToolTip("管理这台电脑的局域网共享和备份")
        self.disconnect_button.setText("仅退出登录" if hosted else "退出登录")
        self.disconnect_button.setToolTip("要停止共享，请点「共享中」。" if hosted else "")
        self.add.setVisible(mode == MEMBERS and not isinstance(self.client, LanClient))
        self.add.setText("邀请成员" if self.inviting else "添加成员")
        self.submit.setVisible(
            mode not in (MEMBERS, AUDIT) and self.me["role"] in ("admin", "publisher")
        )
        self.back.setVisible(mode == HISTORY)
        self.more.setVisible(bool(self.before) and mode in (AUDIT, HISTORY))
        self.filter.setVisible(mode == CATALOG)
        self.reset_search.setVisible(
            bool(self.query.text() or (mode == CATALOG and self.filter.currentIndex()))
        )
        placeholder = {
            CATALOG: f"在 {len(self.catalog)} 项技能中搜索名称、团队版本或提交人"
            if self.catalog
            else "搜索技能、团队版本或提交人",
            MEMBERS: "搜索成员、角色或登录状态",
            AUDIT: "搜索已加载记录中的操作、成员或对象",
            HISTORY: f"在 {self.slug} 已加载的版本中搜索",
            OWN: "搜索近期提交，完整记录见各技能的版本历史",
        }.get(mode, "搜索技能、团队版本或提交人")
        self.query.setPlaceholderText(placeholder)
        self.query.setAccessibleName(placeholder)
        headers = {
            CATALOG: ["技能", "团队版本", "状态"],
            PENDING: ["技能", "团队版本", "评测"],
            OWN: ["我的提交", "团队版本", "状态"],
            HISTORY: ["团队版本", "提交人", "状态"],
            MEMBERS: ["团队成员", "角色", "登录状态"],
            AUDIT: ["操作", "成员", "发生时间"],
        }
        self.grid.setAccessibleName(mode)
        self.grid.setHorizontalHeaderLabels(headers[mode])
        mixed = mode == PENDING and any(0 < r.get("waiting", 0) < r["failed"] for r in self.pending)
        self.grid.setColumnWidth(2, 111 if mode == AUDIT else 166 if mixed else 96)
        self.grid.blockSignals(True)
        self.grid.setRowCount(0)
        self.entries = []
        terms = self.query.text().casefold().split()
        for fields, entry, extra in self.items():
            text = " ".join([*fields, extra]).casefold()
            if not all(word in text for word in terms):
                continue
            i = len(self.entries)
            self.entries.append(entry)
            self.grid.insertRow(i)
            color = (
                AMBER
                if (
                    fields[2]
                    in (
                        "已停用",
                        "待发令牌",
                        "版本不同",
                        "副本待核对",
                        "内容不同",
                        "待审批",
                        "待评测",
                    )
                    or "未通过" in fields[2]
                    or "待验收" in fields[2]
                )
                else TEAL
                if fields[2] in ("可登录", "已安装", "当前发布版")
                else MUTED
            )
            for j, (value, tint) in enumerate(zip(fields, (INK, MUTED, color))):
                item = cell(self.grid, i, j, value, tint)
                item.setToolTip(escape(value))
                if j == 0 and mode in (CATALOG, PENDING, OWN):
                    note = entry["description"] if mode == CATALOG else entry["notes"]
                    item.setData(Qt.ItemDataRole.UserRole, (value, "", " ".join(note.split())))
                    item.setToolTip(escape(value + "\n" + note))
        self.grid.blockSignals(False)
        self.split.setVisible(bool(self.entries))
        self.empty.setVisible(not self.entries)
        if self.entries:
            wanted = self.selection.get(mode)
            index = next((i for i, r in enumerate(self.entries) if r["id"] == wanted), None)
            if mode == HISTORY and wanted and index is None and self.before and not terms:
                self.select(-1)
                self.title.display("尚未加载所选版本")
                self.details.present(
                    [("版本历史", "选择左侧任一版本查看，或加载更早记录，找到原先选择的版本。")]
                )
            else:
                self.grid.setCurrentCell(index or 0, 0)
        else:
            self.select(-1)
            title, hint = {
                CATALOG: (
                    "邀请团队成员",
                    "点「局域网共享」邀请成员。至少需要一位其他成员负责提交或审批。",
                )
                if self.host_admin and not self.inviting and len(self.snapshot["members"]) == 1
                else ("团队还没有可用的技能", "可以先提交本机技能，审批通过后即可安装。")
                if self.submit.isVisibleTo(self)
                else ("团队暂时没有可见的技能", "版本发布后可在这里安装。"),
                PENDING: ("没有待审批的版本", ""),
                OWN: ("没有可见的个人提交", "已发布的技能可以从技能库安装。"),
                MEMBERS: ("没有可见的成员", ""),
                AUDIT: ("尚无审计记录", ""),
                HISTORY: ("没有可见的历史版本", ""),
            }[mode]
            if terms or (mode == CATALOG and self.filter.currentIndex()):
                title, hint = "没有匹配项", "请调整搜索词或筛选条件。"
                if self.before:
                    hint += "也可以继续加载更早的记录。"
            self.empty.display(title, hint)

    def select(self, i, *_):
        self.steps.sync()
        self.selected = self.entries[i] if 0 <= i < len(self.entries) else None
        r = self.selected
        if not r:
            self.title.display("")
            self.details.clear()
            for widget in (self.links, self.details_button, self.install, self.edit, self.rotate):
                widget.hide()
            return
        self.selection[self.mode] = r["id"]
        member = self.mode == MEMBERS
        version = self.mode not in (MEMBERS, AUDIT)
        self.links.setVisible(version)
        self.details_button.setVisible(version)
        self.install.setVisible(version and r["state"] == "published" and r["passed"])
        self.edit.setVisible(member and r["id"] != self.me["id"])
        self.rotate.setVisible(member and r["active"] and not isinstance(self.client, LanClient))
        if member:
            title = r["name"]
            own = r["id"] == self.me["id"]
            invite = self.inviting and not own
            self.rotate.setText(
                ("重新邀请" if r["has_token"] else "生成邀请")
                if invite
                else ("轮换令牌" if r["has_token"] else "生成令牌")
            )
            sections = [
                (f"成员 #{r['id']}   ·   {ROLES[r['role']]}", CAPABILITIES[r["role"]]),
                ("登录状态", access(r)),
                (
                    "授权说明",
                    "请联系主机管理员在本机团队生成或补发邀请。"
                    if isinstance(self.client, LanClient)
                    else "重新邀请后，旧邀请和个人令牌立即失效。请单独发送新邀请。"
                    if invite and r["active"]
                    else "不能在此修改自己的角色或停用自己。轮换本人的令牌后需要重新登录。"
                    if own
                    else "重新启用后需要另发令牌。"
                    if not r["active"]
                    else "更换令牌后，原令牌立即失效。"
                    if r["has_token"]
                    else "请为该成员生成新令牌，获得令牌后才能登录。",
                ),
            ]
        elif self.mode == AUDIT:
            title = audit_name(r)
            sections = [
                (f"记录 #{r['id']}", when(r["at"])),
                ("操作人", r["actor"]),
                ("对象", r["subject"] + "  " + self.subjects.get(r["subject"], "")),
                ("操作说明", r["detail"]),
            ]
        else:
            title = r["name"]
            sections = self.release_sections(r)
        self.title.display(title)
        self.details.present(sections)

    def release_sections(self, r):
        own = r["author_id"] == self.me["id"]
        reviewer = self.me["role"] in ("reviewer", "admin")
        self.preview.setVisible(r["state"] == "published" or reviewer or own)
        self.versions.setVisible(self.mode != HISTORY)
        review = r["state"] == "pending" and reviewer and not own
        self.details_button.setText("评测与审批" if review else "版本详情")
        self.details_button.setObjectName("primary" if review else "")
        self.details_button.style().unpolish(self.details_button)
        self.details_button.style().polish(self.details_button)
        local = self.local(r)
        row = self.installed.get(r["slug"])
        self.install.setText(
            "安装到本机"
            if not row
            else "切换版本"
            if row.team_release_id != r["id"]
            else "核对安装"
        )
        text = {
            "retired": "此版已下架，不能再下载。已安装的本机副本会保留。",
            "withdrawn": "此版已撤回，无法安装。",
            "rejected": "此版未获批准，修改后请使用新的团队版本号提交。",
            "pending": "已提交，需由其他审批者处理。"
            if own
            else "请核对技能内容与评测结果，审批通过后成员才能安装。",
            "published": r["description"] or "未提供适用场景。"
            if r["current"]
            else "这是已发布的历史版本。请先核对版本差异和本机副本。",
        }[r["state"]]
        sections = [(f"{state(r)}   ·   {r['version']}", text)]
        if row and r["state"] == "published":
            sections.append(("本机", f"上次安装 {row.team_version}   ·   {local}"))
        if r["state"] == "pending":
            sections.append(("团队评测", assessment(r)))
        sections.extend(
            [
                (f"提交说明   ·   {r['author']}", r["notes"]),
                ("处理意见", r["comment"]),
                ("变更说明", r["change_comment"]),
                (
                    f"版本 #{r['id']}   ·   {r['slug']}",
                    f"文件内版本 {r['package_version'] or '未标注'}   ·   {when(r['created'])}",
                ),
            ]
        )
        return sections

    def inspect(self):
        if self.selected and not (self.busy or self.stale or self.closed):
            self.host.team_inspect(self, self.selected)

    def install_selected(self):
        if (
            self.selected
            and self.selected["state"] == "published"
            and self.selected["passed"]
            and not (self.busy or self.stale or self.closed)
        ):
            self.host.team_install(self, self.selected)

    def open_selected(self, *_):
        record = self.selected
        if not record or self.busy or self.stale:
            return
        if self.mode == MEMBERS:
            if record["id"] != self.me["id"]:
                self.edit_member()
            return
        if self.mode == AUDIT:
            self.details.setFocus()
            return

        def ready(detail):
            release = detail["release"]
            if any(record[key] != release[key] for key in ("id", "slug", "revision", "digest")):
                raise TeamError("所选版本已变化。", 409)
            self.note("已核对团队版本。")
            dialog = ReleaseDetails(self, detail)
            try:
                if not dialog.exec() or not dialog.command:
                    return
                op, fields = dialog.command
            finally:
                dialog.deleteLater()
            if op == "inspect":
                self.host.team_inspect(self, release)
            else:
                self.commit(op, fields)

        self.request("detail", dict(id=record["id"]), ready)

    def add_member(self):
        dialog = MemberEditor(self)
        try:
            if dialog.exec():
                self.commit("add_member", dialog.payload())
        finally:
            dialog.deleteLater()

    def edit_member(self):
        dialog = MemberEditor(self, self.selected)
        try:
            if dialog.exec():
                self.commit("member", dialog.payload())
        finally:
            dialog.deleteLater()

    def rotate_member(self):
        member = self.selected
        own = member["id"] == self.me["id"]
        invite = self.inviting and not own
        if member["has_token"] and not confirm(
            self,
            "为此成员重新生成邀请？" if invite else "轮换登录令牌？",
            member["name"]
            + "\n\n原令牌将立即失效。"
            + (
                "这会退出当前账号，请保存新令牌并重新登录。"
                if own
                else "旧邀请将失效。请单独发送新的个人邀请。"
                if invite
                else "请将新令牌单独交给这位成员。"
            ),
            "重新邀请" if invite else "轮换令牌",
        ):
            return
        self.commit("rotate", dict(id=member["id"], revision=member["revision"]))

    def commit(self, op, fields):
        def committed(data):
            focus_id = None
            if "member" in data:
                member = data["member"]
                self.selection[MEMBERS] = member["id"]
                self.clear_search()
                if "token" in data:
                    own = member["id"] == self.me["id"]
                    token = data.pop("token")
                    invitation = self.inviting and not own
                    if invitation:
                        server = self.sharing.service
                        try:
                            token = run_busy(
                                self,
                                "正在生成个人邀请…",
                                lambda: server.invite(
                                    token, self.snapshot["team"]["name"], member["name"]
                                ),
                            )
                        except Exception:
                            self.reload(
                                message="成员身份已更新，生成邀请失败。请检查共享状态后重新邀请。"
                            )
                            return
                    panel = Credential(self, member, token, own=own, invitation=invitation)
                    panel.exec()
                    panel.value.clear()
                    panel.deleteLater()
                    if own:
                        self.disconnect_requested.emit()
                        return
                message = f"已更新成员 {member['name']}，{access(member)}。"
            elif op == "suite":
                message = f"已保存 {len(data['cases'])} 条用例。"
                focus_id = next(
                    (r["id"] for r in self.pending if r["slug"] == fields["slug"]), None
                )
                if focus_id:
                    message += "请打开「评测结果」重新评测待审批版本。"
            else:
                release = data["release"]
                focus_id = release["id"]
                outcome = assessment(release) if op in ("evaluate", "attest") else state(release)
                message = f"{release['name']}  {release['version']}  ·  {outcome}"
                if op == "attest":
                    message = f"已记录用例 {fields['index'] + 1} 的验收结果。{message}"
            self.reload(focus_id=focus_id, message=message)

        self.request(op, fields, committed, writing=True)
