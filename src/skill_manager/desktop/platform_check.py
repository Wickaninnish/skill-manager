"""Manual, read-only directory discovery with a user-selected native client."""

from pathlib import Path

from PySide6.QtWidgets import QFileDialog, QLineEdit, QPlainTextEdit

from skill_manager.library import client_probe
from skill_manager.library.platforms import CLIENTS, OPEN, location

from .widgets import Choice, Panel, button, label, line, run_busy


class ClientCheck(Panel):
    def __init__(self, parent, lib, project):
        super().__init__(parent, "核对客户端", 790, 570)
        self.lib = lib
        self.box.addWidget(
            label(
                "检查已登记并启用扫描的标准目录。仅在临时目录复现文件夹名和技能名，"
                "使用合成内容。不会运行技能脚本、发送模型请求或改写当前项目。"
                "实际启停请在客户端核实。Codex 请在「当前项目」查看。",
                "muted",
                True,
            )
        )
        self.client = Choice()
        self.client.setAccessibleName("客户端")
        self.client.addItems(CLIENTS)
        self.client.setCurrentText(OPEN)
        self.project = Choice()
        self.project.setAccessibleName("核对范围")
        self.project.setSizeAdjustPolicy(
            Choice.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.project.addItem("仅个人目录", None)
        projects = set()
        for root in lib.roots.values():
            scope = location(Path(root["path"]), lib.home)
            if root["active"] and scope and scope.project:
                projects.add(scope.project)
        if project:
            projects.add(project)
        for folder in sorted(projects):
            self.project.addItem(f"个人目录和项目  ·  {folder}", folder)
            if folder == project:
                self.project.setCurrentIndex(self.project.count() - 1)
        top = line(label("客户端"), self.client, label("核对范围"), self.project)
        top.setStretch(3, 1)
        self.box.addLayout(top)
        self.program = QLineEdit()
        self.program.setAccessibleName("原生客户端程序")
        self.program.setPlaceholderText("请选择已安装且可信的原生程序")
        self.box.addLayout(line(label("客户端程序"), self.program, button("浏览…", self.browse)))
        self.name = QLineEdit()
        self.name.setAccessibleName("要核对的技能名")
        self.name.setPlaceholderText("技能名，留空核对全部。Qoder 也可填写目录名")
        self.start = button("开始核对", self.verify, "primary")
        self.box.addLayout(line(self.name, self.start))
        self.tip = label("", "sub", True)
        self.box.addWidget(self.tip)
        self.output = QPlainTextEdit()
        self.output.setReadOnly(True)
        self.output.setAccessibleName("隔离清单核对结果")
        self.output.setPlaceholderText("确认程序路径可信后点「开始核对」。结果只在此窗口显示。")
        self.box.addWidget(self.output, 1)
        self.box.addLayout(line(None, button("完成", self.accept)))
        self.client.currentIndexChanged.connect(self.choose)
        self.project.currentIndexChanged.connect(self.choose)
        self.name.textChanged.connect(self.output.clear)
        self.program.textChanged.connect(self.output.clear)
        self.choose()

    def choose(self):
        self.output.clear()
        client = self.client.currentText()
        program = client_probe.find_client(client, self.project.currentData())
        self.program.setText(str(program) if program else "")
        self.tip.setText(
            {
                OPEN: "OpenCode 1 读取本地清单。OpenCode 2 在本机启动临时服务，等清单就绪后核对并关闭。两代数据相互隔离。",
                "Qoder": "按清单返回的位置核对真实入口。平铺 ZIP 的目录名可能与声明名不同。",
                "Claude Code": "仅初始化命令清单。个人目录和项目目录同名时，请按实际来源核对。",
            }[client]
        )

    def browse(self):
        path, _ = QFileDialog.getOpenFileName(self, "选择可信的客户端程序", self.program.text())
        if path:
            self.program.setText(path)

    def verify(self):
        project, client = self.project.currentData(), self.client.currentText()
        path, name = Path(self.program.text().strip()), self.name.text().strip()
        self.output.clear()
        try:
            result = run_busy(
                self,
                f"正在核对 {client} 的临时清单…",
                lambda: client_probe.check(self.lib, project, client, path, name),
            )
            self.output.setPlainText(result.render())
        except (OSError, ValueError, RuntimeError) as exc:
            self.output.setPlainText(f"本次未核实\n{exc}")
