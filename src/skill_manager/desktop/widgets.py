"""Native controls shared by the library window and operation previews."""

from __future__ import annotations

from functools import lru_cache

from PySide6.QtCore import QRectF, QSize, Qt, QThread
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

TEAL = "#087F75"
INK = "#19283D"
MUTED = "#657589"
AMBER = "#A55B11"
STYLES = """
QWidget { color: #19283d; font-size: 13px; }
QMainWindow, QDialog, QWidget#main {background:white;}
QFrame#nav {background:#f3f6f9;border-right:1px solid #e2e8ee;}
QLabel {background:transparent;}
QLabel#brand {font-size:18px;font-weight:700;letter-spacing:-0.45px;}
QLabel#title {font-size:23px;font-weight:700;}
QLabel#heading {font-size:15px;font-weight:600;}
QLabel#sub {font-size:12px;color:#647589;}
QLabel#muted {color:#657589;}
QLabel#badge {background:#e0f3f0; color:#08776d; border-radius:9px;padding:2px 8px;font-weight:600;}
QLabel#warn {color:#96500c;background:#fff5e4;padding:8px;border-radius:5px;}
QFrame#divider {border:0;background:#dfe6ed;max-height:1px; min-height:1px;}
QPushButton, QComboBox, QLineEdit {background:#fff; border:1px solid #d7e0e7; border-radius:7px; padding:7px 12px; min-height:18px; }
QPushButton {font-weight:500;}
QPushButton:hover, QComboBox:hover {background:#f0f7f7;border-color:#93c5be;}
QPushButton:pressed {background:#daeeeb;}
QPushButton:disabled {background:#f4f6f8; color:#9eabb9;border-color:#e4eaee;}
QPushButton#primary {background:#087f75;color:white;border:1px solid #087f75;font-weight:600;}
QPushButton#primary:hover {background:#066e66;}
QPushButton#primary:disabled {background:#85bfb8;border-color:#85bfb8;}
QPushButton#danger {color:#b03636;background:#fff;border:1px solid #f0d0d0;}
QPushButton#danger:hover {background:#fff3f2;}
QPushButton#side, QPushButton#selected {text-align:left;border:0;background:transparent;padding:7px 12px;color:#425368;font-size:14px;}
QPushButton#selected {color:#076f66;background:#d8eeeb;font-weight:600;}
QPushButton#side:hover, QPushButton#quiet:hover {background:#e6edf1;}
QPushButton#quiet {border:0;color:#436079;background:transparent;padding:5px;}
QPushButton#link {border:0;color:#087f75;padding:5px;}
QPushButton#copies {background:#f3f6f9;color:#506681;border:0;padding:4px 9px;font-size:12px;}
QPushButton#copies:hover, QPushButton#copies:checked {background:#dcefea;color:#076f66;}
QPushButton:focus, QLineEdit:focus, QComboBox:focus {border:1px solid #087f75;}
QLineEdit {padding:7px 10px;selection-background-color:#087f75;}
QComboBox {padding-right:18px;}
QComboBox::drop-down {border:0;width:22px;}
QComboBox QAbstractItemView {background:white;selection-background-color:#dcf2ed;selection-color:#08776d;}
QPlainTextEdit {background:#f6f8fa;border:1px solid #dee5ed;padding:8px;border-radius:6px;selection-background-color:#087f75;}
QTableWidget {background:white;gridline-color:transparent;border:0;outline:none;selection-background-color:#e9f6f4;selection-color:#19283d;}
QTableWidget::item {border-bottom:1px solid #ebeff3; padding:0px 4px;}
QTableWidget::item:hover {background:#f3f9f8;}
QHeaderView::section {background:#f4f7fa;color:#57697f; padding:9px 7px;border:0;border-bottom:1px solid #e2e8ee; font-size:12px;font-weight:500;}
QScrollArea {border:0;background: transparent;}
QScrollBar:vertical {width:9px; background:transparent;margin:0;}
QScrollBar::handle:vertical {background:#c6d2dc;min-height:25px;border-radius:4px;}
QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical {height:0;}
QScrollBar::add-page:vertical,QScrollBar::sub-page:vertical {background:transparent;}
QCheckBox {spacing:8px;background:transparent;}
QCheckBox::indicator {width:14px;height:14px;}
QCheckBox::indicator:unchecked {border:1px solid #a1b2c1;border-radius:3px;background:white;}
QCheckBox::indicator:unchecked:hover {border-color:#087f75;background:#dcf2ed;}
QCheckBox::indicator:checked {border:1px solid #087f75;border-radius:3px;background:#bce9e1;}
QToolTip {color:white;background:#23364d;border:none;padding:5px;}
"""
PATHS = {
    "archive": "M3 4h18v4H3z M5 8v12h14V8M10 12h4",
    "layers": "M2 7l10-5 10 5-10 5z M2 12l10 5 10-5 M2 17l10 5 10-5",
    "library": "M4 4h4v16H4z M10 4h4v16h-4z M15.5 5l3.5-1 3 15-3.5 1z",
    "star": "M12 2l3.05 6.3 7 .94-5 4.86 1.2 6.9-6.25-3.3-6.25 3.3 1.2-6.9-5-4.86 7-.94z",
    "sync": "M20 11a8 8 0 0 0-14-4L4 9m0-5v5h5M4 13a8 8 0 0 0 14 4l2-2m0 5v-5h-5",
    "download": "M12 3v12m-5-5 5 5 5-5M4 16v4h16v-4",
    "upload": "M12 17V3m-5 5 5-5 5 5M4 16v4h16v-4",
    "compass": "M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0 M16 8l-2 6-6 2 2-6z",
    "folder": "M3 6q0-2 2-2h5l2 3h7q2 0 2 2v9q0 2-2 2H5q-2 0-2-2z M3 10h18",
    "history": "M4 9a9 9 0 1 1 0 7M3 4v6h6m3-3v6l4 2",
    "platform": "M3 4h18v13H3z M12 17v4m-5 0h10",
    "plus": "M5 12h14M12 5v14",
    "box": "M3 7l9-5 9 5v10l-9 5-9-5z M3 7l9 5 9-5m-9 5v10M7.5 4.5l9 5",
    "search": "M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0 M15 15l6 6",
    "next": "M9 5l7 7-7 7",
    "check": "M4 12l5 5 11-11",
    "edit": "M4 16L16 4l4 4L8 20H4zM13 7l4 4",
    "trash": "M3 6h18M9 6V3h6v3M5 6l1 15h12l1-15M10 10v7m4-7v7",
}


@lru_cache(maxsize=120)
def icon(name: str, color: str = MUTED) -> QIcon:
    if name == "logo":
        body = """<rect width="24" height="24" rx="6" fill="#087F75"/>
        <path fill="#82ddcc" d="M3 15l9 5 9-5-9-5z"/>
        <path fill="#087F75" d="M3 13l9 5 9-5-9-5z"/>
        <path fill="#fff" d="M3 10l9 5 9-5-9-5z"/>"""
    else:
        fill = color if name == "star" and color == "#ca8509" else "none"
        body = f'<path d="{PATHS[name]}" fill="{fill}" stroke="{color}" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"/>'
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">{body}</svg>'
    pixmap = QPixmap(96, 96)
    pixmap.fill(Qt.GlobalColor.transparent)
    p = QPainter(pixmap)
    QSvgRenderer(svg.encode()).render(p, QRectF(0, 0, 96, 96))
    p.end()
    return QIcon(pixmap)


def label(text: str, kind: str = "", wrap: bool = False) -> QLabel:
    value = QLabel()
    value.setTextFormat(Qt.TextFormat.PlainText)
    value.setText(text)
    value.setObjectName(kind)
    value.setWordWrap(wrap)
    return value


def button(text: str, fn, kind: str = "", symbol: str = "") -> QPushButton:
    b = QPushButton(text)
    b.setObjectName(kind)
    b.setAutoDefault(False)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    if symbol:
        b.setIcon(
            icon(
                symbol,
                {"primary": "white", "link": TEAL, "selected": TEAL, "danger": "#b03636"}.get(
                    kind, MUTED
                ),
            )
        )
        b.setIconSize(QSize(17, 17))
    b.clicked.connect(lambda: fn())
    return b


def line(*widgets) -> QHBoxLayout:
    layout = QHBoxLayout()
    layout.setSpacing(9)
    for w in widgets:
        if w is None:
            layout.addStretch()
        elif isinstance(w, QWidget):
            layout.addWidget(w)
        else:
            layout.addLayout(w)
    return layout


def divider():
    frame = QFrame()
    frame.setObjectName("divider")
    return frame


def table(headers, sizes, height=44):
    t = QTableWidget(0, len(headers))
    t.setHorizontalHeaderLabels(headers)
    t.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
    t.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
    t.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
    t.setShowGrid(False)
    t.setWordWrap(False)
    t.verticalHeader().hide()
    t.verticalHeader().setDefaultSectionSize(height)
    t.horizontalHeader().setDefaultAlignment(
        Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft
    )
    t.horizontalHeader().setMinimumSectionSize(24)
    t.setHorizontalScrollMode(QTableWidget.ScrollMode.ScrollPerPixel)
    for i, size in enumerate(sizes):
        if size:
            t.setColumnWidth(i, size)
        else:
            t.horizontalHeader().setSectionResizeMode(i, QHeaderView.ResizeMode.Stretch)
    return t


def cell(t, row, col, text, color=INK, check=None):
    item = QTableWidgetItem(str(text))
    item.setToolTip(str(text) if len(str(text)) > 20 else "")
    item.setForeground(QColor(color))
    if check is not None:
        item.setCheckState(Qt.CheckState.Checked if check else Qt.CheckState.Unchecked)
    t.setItem(row, col, item)
    return item


def checked(t) -> list[int]:
    return [
        i
        for i in range(t.rowCount())
        if not t.isRowHidden(i) and t.item(i, 0).checkState() == Qt.CheckState.Checked
    ]


def mark_visible(t, on):
    t.blockSignals(True)
    for i in range(t.rowCount()):
        if not t.isRowHidden(i):
            t.item(i, 0).setCheckState(Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)
    t.blockSignals(False)


def confirm(parent, title, message, action="确认") -> bool:
    dlg = QMessageBox(parent)
    dlg.setWindowTitle("Skill Manager")
    dlg.setTextFormat(Qt.TextFormat.PlainText)
    dlg.setText(title)
    dlg.setInformativeText(message)
    ok = dlg.addButton(action, QMessageBox.ButtonRole.AcceptRole)
    cancel = dlg.addButton("取消", QMessageBox.ButtonRole.RejectRole)
    dlg.setDefaultButton(cancel)
    dlg.exec()
    return dlg.clickedButton() == ok


def notice(parent, title, message):
    box = QMessageBox(parent)
    box.setTextFormat(Qt.TextFormat.PlainText)
    box.setWindowTitle("Skill Manager")
    box.setText(title)
    box.setInformativeText(str(message)[:2200])
    box.addButton("知道了", QMessageBox.ButtonRole.AcceptRole)
    box.exec()


class Panel(QDialog):
    def __init__(self, parent, title, width=610, height=0):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.box = QVBoxLayout(self)
        self.box.setSpacing(14)
        self.box.setContentsMargins(24, 22, 24, 22)
        self.box.addWidget(label(title, "title"))
        if height:
            self.resize(width, height)
        else:
            self.setMinimumWidth(width)

    def actions(self, text, callback=None, extra=None, kind="primary"):
        self.action = button(text, callback or self.accept, kind)
        self.box.addLayout(
            line(*([extra] if extra else []), None, button("取消", self.reject), self.action)
        )


class Job(QThread):
    def __init__(self, fn):
        super().__init__()
        self.fn = fn
        self.error = None
        self.value = None

    def run(self):
        try:
            self.value = self.fn()
        except Exception as exc:
            self.error = exc


def run_busy(parent, message, fn):
    """Keep Qt responsive while preventing concurrent edits to the current library."""
    job = Job(fn)
    dlg = QDialog(
        parent,
        Qt.WindowType.Dialog | Qt.WindowType.CustomizeWindowHint | Qt.WindowType.WindowTitleHint,
    )
    dlg.setWindowTitle("Skill Manager")
    dlg.setMinimumWidth(360)
    layout = QVBoxLayout(dlg)
    layout.setContentsMargins(24, 24, 24, 24)
    layout.addWidget(label(message, "heading"))
    from PySide6.QtWidgets import QProgressBar

    progress = QProgressBar()
    progress.setRange(0, 0)
    layout.addWidget(progress)
    job.finished.connect(dlg.accept)
    dlg.reject = lambda: None
    job.start()
    dlg.exec()
    job.wait()
    if job.error:
        raise job.error
    return job.value


class DirectoryChecks(QWidget):
    def __init__(self, roots: dict, selected=()):
        super().__init__()
        self.setObjectName("destinations")
        self.setStyleSheet("QWidget#destinations {background:white;}")
        self.checks = {}
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        for rid, root in roots.items():
            cb = QCheckBox(
                root["name"].replace("&", "&&") + "    " + root["path"].replace("&", "&&")
            )
            cb.setChecked(rid in selected)
            cb.setToolTip(root["path"])
            box.addWidget(cb)
            self.checks[rid] = cb
        if not roots:
            box.addWidget(label("没有可写的技能目录，请先到「平台目录」添加。", "muted", True))

    def selected(self):
        return [k for k, c in self.checks.items() if c.isChecked()]
