"""Native controls shared by the library window and operation previews."""

from __future__ import annotations

from functools import lru_cache

from PySide6.QtCore import QRectF, QSize, Qt, QThread
from PySide6.QtGui import QColor, QIcon, QKeySequence, QPainter, QPixmap, QShortcut
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

TEAL = "#007868"
INK = "#19293E"
MUTED = "#566B81"
AMBER = "#A35210"
NAV_ICON = "#95aabd"
NAV_ACTIVE = "#70E3CC"
SELECTED_ROW = "#E7F6F2"
STYLES = """
QWidget {color:#19293e; font-size:13px;}
QMainWindow, QDialog, QWidget#main {background:#fff;}
QLabel {background:transparent;}
QLabel#title {font-size:24px;font-weight:700;}
QLabel#name {font-size:17px;font-weight:650;}
QLabel#heading {font-size:15px;font-weight:600;}
QLabel#count {max-height:19px;font-size:14px;font-weight:600;color:#465b71;background:#edf2f7;padding:3px 9px;border-radius:6px;}
QLabel#caption, QLabel#muted {color:#51667c;}
QLabel#sub {font-size:12px;color:#566b81;}
QLabel#badge {background:#e3f6f0;color:#076c60;border-radius:6px;padding:3px 8px;font-weight:600;}
QLabel#risk {font-size:14px;color:#994a0d;font-weight:600;}
QLabel#good {color:#007566;font-weight:600;}
QLabel#warn {color:#904609;background:#fff4df;padding:8px;border-radius:6px;}
QLabel#scope {color:#185952;background:#e9f7f4;border-radius:6px;padding:8px 10px;}
QFrame#evidence {background:#f6f8fa;border:1px solid #e6ebef;border-radius:10px;}
QPushButton#stepSkill {background:transparent;min-height:24px;min-width:24px;padding:0;border:1px solid transparent;border-radius:5px;}
QPushButton#stepSkill:hover {background:#e4ecf2;}
QPushButton#stepSkill:focus {border-color:#008676;}
QWidget#filterBar QPushButton#chip {font-size:12px;border:1px solid #c8e4dc;background:#edf8f5;color:#086659;min-height:18px;padding:3px 9px;border-radius:6px;}
QWidget#filterBar QPushButton#chip:hover {background:#d8f2ec;}
QWidget#filterBar QPushButton#chip:focus {border-color:#007868;}
QWidget#filterBar QComboBox {min-height:20px;padding:5px 24px 5px 10px;}
QFrame#evidence QTextEdit#evidenceText {background:transparent;padding:0;border:none;}
QPushButton#stepSkill:disabled {background:transparent;border-color:transparent;}
QFrame#batch QLabel#sub {color:#11665d;}
QLabel#numberInList {font-size:12px;color:#546a7e;padding-right:2px;}
QLabel#stageTitle {color:#233b53;font-size:15px;font-weight:600;}
QLabel#stageNote {color:#51667c;font-size:13px;}
QWidget#planQueue QComboBox {margin:8px 4px;padding:3px 9px;background:#f8fafc;border-color:#dce4ed;}
QWidget#planQueue QComboBox:focus, QWidget#planQueue QComboBox:hover {border-color:#81bfb5;}
QWidget#planQueue QComboBox[rule="on"] {color:#006658;background:#e6f6f1;border-color:#b1dfd2;}
QWidget#planQueue QComboBox[rule="off"] {color:#954c12;background:#fff5e6;border-color:#f1d7b7;}
QFrame#divider {border:0;background:#dce4ed;max-height:1px;min-height:1px;}
QWidget#paper, QScrollArea#transparent, QScrollArea#transparent > QWidget {background:transparent;}
QFrame#context {background:transparent;}
QFrame#batch {background:#e5f6f1;border:1px solid #bde5da;border-radius:8px;}
QFrame#batch QPushButton {padding:5px 8px;}
QFrame#nav QLabel#categoryCount {color:#a8bed1;font-size:12px;}
QWidget#issue {background:#fff;border:1px solid #dce5ed;border-radius:9px;}
QWidget#issue[urgent="true"] {background:#fffbf4;border:1px solid #f3d9b5;}
QPushButton#selected QLabel#categoryCount {color:#8fe3d3;}
QWidget#folders QPushButton {min-height:23px;}
QSplitter::handle:horizontal:hover {background:#d9eeeb;}
QTableWidget#skills QPushButton#quiet {padding:0;border:0;}
QTableWidget#skills QPushButton#quiet:hover {background:#dceeea;}

QLabel#key {background:#eef2f6;color:#536b83;border:1px solid #dee5ed;border-radius:4px;font-size:11px;padding:1px 5px;}
QPushButton, QComboBox, QLineEdit {background:#fff;border:1px solid #d4dde7;border-radius:7px;padding:7px 12px;min-height:18px;}
QPushButton {font-weight:500;}
QPushButton:hover, QComboBox:hover, QLineEdit:hover {background:#f7fafc;border-color:#9eb4c6;}
QPushButton:pressed {background:#e5eeef;border-color:#9cbfbb;}
QPushButton:disabled, QComboBox:disabled, QLineEdit:disabled {background:#f4f6f9;color:#8795a5;border-color:#e3e9ef;}
QPushButton#primary {background:#007868;color:white;border:1px solid #007868;font-weight:600;}
QPushButton#primary:hover {background:#006859;}
QPushButton#primary:pressed {background:#05574b;}
QPushButton#primary:focus {border-color:#003e36;}
QPushButton#primary:disabled {background:#9bc7bf;border-color:#9bc7bf;}
QPushButton#danger {color:#b0353e;border-color:#ecc9cf;}
QPushButton#danger:hover {background:#fef1f2;}
QPushButton#danger:disabled {color:#8593a2;background:#f4f6f8;border-color:#dfe5eb;}
QPushButton#quiet, QPushButton#link, QPushButton#source {border:1px solid transparent;background:transparent;padding:4px;color:#4f667f;}
QPushButton#quiet:hover {background:#e9eff5;}
QPushButton#link {color:#006f61;}
QPushButton#link:hover {background:#dcf3ee;}
QPushButton#source {text-align:left;color:#23394e;font-weight:600;padding:4px 1px;}
QPushButton#source:hover {color:#007868;background:#e2f3ef;}
QPushButton#small {padding:4px 9px;min-height:17px;}
QPushButton#small:hover {border-color:#76b5ae;}
QPushButton#copies {background:#f0f4f8;color:#485e78;border:1px solid transparent;padding:4px 8px;font-size:12px;}
QPushButton#copies:hover, QPushButton#copies:checked {background:#dcf3ee;color:#076f61;}
QPushButton#tab {background:transparent;color:#506379;border:1px solid transparent;border-radius:6px;padding:7px 8px;}
QPushButton#tab:hover {background:#f0f5f8;color:#22394d;}
QPushButton#tab:checked {color:#006555;background:#dff3ee;font-weight:600;}
QPushButton#tab:disabled {color:#7a899b;}
QPushButton#tab:focus {border-color:#008676;}
QPushButton#preview {min-height:20px;padding:7px 9px;}
QPushButton#preview:checked, QComboBox[filtered="true"] {background:#e9f6f2;border-color:#c4e5dc;color:#07695d;}
QPushButton:focus, QPushButton#link:focus, QPushButton#quiet:focus, QPushButton#source:focus, QPushButton#copies:focus, QPushButton#preview:focus, QLineEdit:focus, QComboBox:focus {border-color:#008676;}
QLineEdit {padding:7px 10px;selection-background-color:#007868;selection-color:white;placeholder-text-color:#687c91;}
QLineEdit#search {background:#fff;font-size:13px;padding:7px 8px;min-height:20px;}
QLineEdit#search:focus {border-color:#008676;}
QComboBox[filterBox="true"] {min-height:22px;}
QPushButton#reset {padding:7px;border:1px solid transparent;min-height:20px;background:transparent;}
QPushButton#reset:hover {background:#e9eff5;}
QPushButton#reset:focus {border-color:#007868;}
QPushButton#reset:disabled {background:transparent;}
QPushButton#projectWork {border:0;border-radius:5px;color:#995014;background:#fff2df;padding:3px 8px;}
QPushButton#projectWork:hover, QPushButton#projectWork:focus {background:#ffe7bf;}
QLabel#step {border:1px solid #b8dfd7;border-radius:12px;background:#def4ef;color:#08695e;font-size:12px;font-weight:600;}
QFrame#start {background:#f5f8fb;border:1px dashed #bbccd9;border-radius:10px;}
QFrame#start[receiving="true"] {background:#e7f6f2;border-color:#007868;}
QLabel#help {font-size:14px;font-weight:600;color:#293f56;}
QFrame#nav QPushButton#quiet {padding:3px;min-height:17px;}

QComboBox {padding-right:18px;}
QComboBox::drop-down {border:0;width:22px;}
QComboBox QAbstractItemView, QMenu {background:white;border:1px solid #d6e1ea;selection-background-color:#e4f5f0;selection-color:#006b5c;}
QMenu {padding:4px;}
QMenu#skillMenu {padding:5px;}
QMenu#skillMenu::item {padding:8px 16px 8px 8px;}
QMenu#skillMenu::item:disabled {color:#6f8093;}
QMenu::item {padding:6px 18px;border-radius:4px;}
QMenu::item:selected {background:#e4f5f0;color:#006b5c;}
QMenu::item:disabled {color:#8795a5;}
QMenu::separator {height:1px;background:#dce4ed;margin:4px 7px;}
QPlainTextEdit, QTextEdit {background:#f6f8fb;border:1px solid #dfe6ee;padding:8px;border-radius:7px;selection-background-color:#007868;selection-color:white;}
QTextEdit#evidenceText {background:#f5f8fb;border-radius:9px;padding:10px;}
QPlainTextEdit:focus, QTextEdit:focus {border-color:#008676;}
QTableWidget {background:white;gridline-color:transparent;border:0;outline:none;selection-background-color:#e7f6f2;selection-color:#19293e;}
QTableWidget::item {border-bottom:1px solid #edf1f4;padding:0px 4px;}
QTableWidget::item:hover {background:#f4f9fa;}
QTableWidget::item:selected {background:#e7f6f2;color:#19293e;}
QHeaderView::section {background:#f6f8fa;color:#53657a;padding:7px 7px;border:0;border-bottom:1px solid #e8eef1;font-size:12px;font-weight:500;}
QScrollArea {border:0;background:transparent;}
QScrollBar:vertical {width:8px;background:transparent;margin:0;}
QScrollBar::handle:vertical {background:#c9d4df;min-height:26px;border-radius:4px;}
QScrollBar::handle:vertical:hover {background:#93a8bb;}
QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical {height:0;}
QScrollBar::add-page:vertical,QScrollBar::sub-page:vertical {background:transparent;}
QCheckBox {spacing:7px;background:transparent;}
QCheckBox:disabled {color:#68798a;}
QCheckBox::indicator {width:14px;height:14px;}
QCheckBox::indicator:unchecked {border:1px solid #a1b2c1;border-radius:3px;background:white;}
QCheckBox::indicator:unchecked:hover {border-color:#007868;background:#dcf2ed;}
QToolTip {color:white;background:#23364d;border:none;padding:5px;}

QFrame#nav, QWidget#folders {background:#192a3c;}
QFrame#nav QLabel#brand {color:#f7fbff;font-size:18px;font-weight:700;letter-spacing:-0.4px;}
QFrame#nav QLabel#section {font-size:12px;font-weight:600;color:#99aec3;padding-left:11px;}
QFrame#nav QLabel#projectNote {color:#b2c3d3;font-size:12px;padding:1px 4px 2px 10px;}
QFrame#nav QFrame#divider {background:#31455b;}
QFrame#nav QPushButton#project {text-align:left;background:#24394f;color:#f3f8fc;border:1px solid #395065;padding:9px 10px;font-weight:600;}
QFrame#nav QPushButton#project:hover {background:#304860;border-color:#5f7991;}
QFrame#nav QPushButton#side, QFrame#nav QPushButton#selected {text-align:left;border:1px solid transparent;background:transparent;padding:2px 10px;color:#c7d5e1;font-size:14px;}
QFrame#nav QPushButton#side:hover, QFrame#nav QPushButton#quiet:hover {background:#263d54;color:white;}
QFrame#nav QPushButton#selected {color:#a1f2df;background:#204a4f;font-weight:600;}
QFrame#nav QPushButton#selected:hover {background:#1c585c;}
QFrame#nav QPushButton:focus {border-color:#83d2c3;}
QFrame#nav QPushButton#side:focus, QFrame#nav QPushButton#selected:focus, QFrame#nav QPushButton#project:focus {border-color:#83d2c3;}
QFrame#nav QScrollBar::handle:vertical {background:#445d74;}
QFrame#nav QScrollBar:vertical {width:5px;}
"""
PATHS = {
    "filter": "M3 5h18M6 12h12M10 19h4",
    "density": "M3 5h2m4 0h12M3 10h2m4 0h12M3 15h2m4 0h12M3 20h2m4 0h12",
    "options": "M4 11a1 1 0 1 1 0 2 1 1 0 0 1 0-2M12 11a1 1 0 1 1 0 2 1 1 0 0 1 0-2M20 11a1 1 0 1 1 0 2 1 1 0 0 1 0-2",
    "up": "M6 15l6-6 6 6",
    "close": "M6 6l12 12m0-12L6 18",
    "copy": "M9 8h11v13H9z M15 8V3H4v13h5",
    "preview": "M4 4h16q1 0 1 1v14q0 1-1 1H4q-1 0-1-1V5q0-1 1-1zM14 4v16",
    "keyboard": "M3 5h18q1 0 1 1v12q0 1-1 1H3q-1 0-1-1V6q0-1 1-1zM6 9h.2m3.8 0h.2m3.8 0h.2m3.8 0h.2M6 12h.2m3.8 0h.2m3.8 0h.2m3.8 0h.2M8 15h8",
    "reset": "M3 10a9 9 0 1 1 1 7M3 4v6h6",
    "chart": "M4 4v16h17M9 15v-4m5 4V5m5 10V8",
    "brush": "M8 14L19 3a2 2 0 0 1 3 3L11 17M4 16a4 4 0 0 1 7 2c0 4-6 4-9 3q2-2 2-5z",
    "terminal": "M3 5h18v14H3z M7 9l3 3-3 3 M13 15h4",
    "unfold": "M8 9l4-4 4 4M8 15l4 4 4-4",
    "team": "M10 12a4 4 0 1 0 0-8 4 4 0 1 0 0 8M2 21v-2a5 5 0 0 1 5-5h6a5 5 0 0 1 5 5v2M17 4a4 4 0 0 1 0 8m2 3a5 5 0 0 1 3 5v1",
    "growth": "M4 20V12m6 8V9m6 11v-5M3 8l6-5 6 6 6-6m-6 0h6v6",
    "alert": "M12 3L1.8 20h20.4z M12 9v5m0 3v.3",
    "info": "M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0 M12 11v5 M12 7.5v.2",
    "compare": "M3 6h16l-4-4m6 16H5l4 4M19 6l-4 4M5 18l4-4",
    "file": "M5 2h9l5 5v15H5z M14 2v6h5M9 12h6M9 16h4",
    "sliders": "M3 6h5m4 0h9M3 18h9m4 0h5 M8 3h4v6H8zM12 15h4v6h-4z",
    "code": "M7 7l-5 5 5 5m10-10 5 5-5 5M14 4l-4 16",
    "pulse": "M2 12h5l3-9 4 18 3-9h5",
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
    "down": "M6 9l6 6 6-6",
    "check": "M4 12l5 5 11-11",
    "edit": "M4 16L16 4l4 4L8 20H4zM13 7l4 4",
    "trash": "M3 6h18M9 6V3h6v3M5 6l1 15h12l1-15M10 10v7m4-7v7",
}


@lru_cache(maxsize=120)
def icon(name: str, color: str = MUTED) -> QIcon:
    if name == "logo":
        body = """<rect width="24" height="24" rx="6.5" fill="#068474"/>
        <path fill="#72e4c9" d="M2.8 15.8 12 21l9.2-5.2-2.7-1.5L12 18l-6.5-3.7z"/>
        <path fill="#b2f8e7" d="M2.8 12 12 17.2l9.2-5.2-2.7-1.5-6.5 3.7-6.5-3.7z"/>
        <path fill="#fff" d="M2.8 8.1 12 13.2l9.2-5.1L12 3z"/>"""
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


def skill_symbol(name, grouped=False):
    """Use the same visual cue in the list and its inspector."""
    if grouped:
        return "layers", "#007868", "#ccefe6"
    name = name.casefold()
    for terms, symbol, color, backdrop in (
        (("design", "style", "image", "brand"), "brush", "#7953ae", "#f0e9fc"),
        (("code", "debug", "threejs", "frontend", "api"), "code", "#3368b8", "#e5efff"),
        (("report", "pdf", "doc", "slide", "present"), "file", "#bd5a35", "#ffede4"),
        (("data", "forecast", "stat", "xls"), "chart", "#087364", "#e0f5ec"),
        (("git", "cli", "shell", "command"), "terminal", "#3d5a82", "#e6edf7"),
    ):
        if any(term in name for term in terms):
            return symbol, color, backdrop
    return "box", "#536b89", "#eaf0f7"


def skill_tile(painter, rect, name, grouped):
    symbol, color, background = skill_symbol(name, grouped)
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(background))
    painter.drawRoundedRect(rect, 9, 9)
    inset = rect.width() // 5
    icon(symbol, color).paint(painter, rect.adjusted(inset, inset, -inset, -inset))
    painter.restore()


class Search(QLineEdit):
    """A clearable page search with an unobtrusive hint when there's room for it."""

    def __init__(self):
        super().__init__()
        self.setObjectName("search")
        self.addAction(icon("search"), QLineEdit.ActionPosition.LeadingPosition)
        self.clear_action = self.addAction(icon("close"), QLineEdit.ActionPosition.TrailingPosition)
        self.clear_action.setText("清除搜索")
        self.clear_action.setToolTip("清除搜索")
        self.clear_action.setVisible(False)
        self.clear_action.triggered.connect(self.clear)
        self.textChanged.connect(lambda text: self.clear_action.setVisible(bool(text)))

    def setText(self, value):
        super().setText(value)
        # Programmatic tab changes can temporarily block textChanged signals.
        self.clear_action.setVisible(bool(self.text()))

    def bind_results(self, grid):
        """Use the first visible result if filtering hid the previous selection."""

        def focus():
            if not grid.isVisible() or not grid.isEnabled():
                return
            i = grid.currentRow()
            if i < 0 or grid.isRowHidden(i):
                i = next((i for i in range(grid.rowCount()) if not grid.isRowHidden(i)), -1)
            if i >= 0:
                col = max(0, grid.currentColumn())
                grid.setCurrentCell(i, col)
                grid.setFocus(Qt.FocusReason.ShortcutFocusReason)

        for key, fn in (
            ("Down", focus),
            ("Escape", lambda: self.clear() if self.text() else focus()),
        ):
            hotkey = QShortcut(QKeySequence(key), self, activated=fn)
            hotkey.setContext(Qt.ShortcutContext.WidgetShortcut)

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.text() or self.hasFocus() or not self.isEnabled():
            return
        if self.width() < self.fontMetrics().horizontalAdvance(self.placeholderText()) + 115:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = self.rect().adjusted(self.width() - 64, 8, -10, -8)
        painter.setPen(QColor("#dce4ed"))
        painter.setBrush(QColor("#edf1f6"))
        painter.drawRoundedRect(rect, 4, 4)
        painter.setPen(QColor("#536b83"))
        font = self.font()
        font.setPixelSize(11)
        painter.setFont(font)
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, "Ctrl + K")


class Choice(QComboBox):
    """The custom Fusion style removes the native combo arrow on Windows."""

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        icon("down").paint(painter, self.width() - 23, (self.height() - 15) // 2, 15, 15)
        painter.end()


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


class StepGuide(QFrame):
    """A short, readable introduction shared by the local and team workflows."""

    def __init__(self, title=""):
        super().__init__()
        self.setObjectName("evidence")
        body = QVBoxLayout(self)
        body.setContentsMargins(20, 18, 20, 18)
        body.setSpacing(14)
        self.heading = label(title, "stageTitle")
        body.addWidget(self.heading)
        self.steps = []
        for i in range(3):
            index = label(str(i + 1), "step")
            index.setAlignment(Qt.AlignmentFlag.AlignCenter)
            index.setFixedSize(24, 24)
            head, detail = label("", "help"), label("", "stageNote", True)
            self.steps.append((head, detail))
            words = QVBoxLayout()
            words.setSpacing(4)
            words.addWidget(head)
            words.addWidget(detail)
            step = line(index, words)
            step.setAlignment(index, Qt.AlignmentFlag.AlignTop)
            step.setStretch(1, 1)
            body.addLayout(step)

    def display(self, title, steps):
        self.heading.setText(title)
        for (head, detail), (name, note) in zip(self.steps, steps):
            head.setText(name)
            detail.setText(note)


class EmptyMessage(QFrame):
    """A short explanation with the next available action for an empty list."""

    def __init__(self, symbol, title="", hint=""):
        super().__init__()
        box = QVBoxLayout(self)
        box.setSpacing(8)
        box.setContentsMargins(10, 6, 10, 6)
        box.addStretch()
        mark = label("")
        mark.setPixmap(icon(symbol, TEAL).pixmap(32, 32))
        box.addWidget(mark, 0, Qt.AlignmentFlag.AlignCenter)
        self.heading = label("", "heading")
        box.addWidget(self.heading, 0, Qt.AlignmentFlag.AlignCenter)
        self.detail = label("", "muted", True)
        self.detail.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.detail.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        box.addWidget(self.detail)
        box.addStretch()
        self.display(title, hint)

    def display(self, title, hint):
        self.heading.setText(title)
        self.detail.setText(hint)
        self.detail.setVisible(bool(hint))


def table(headers, sizes, height=44):
    t = QTableWidget(0, len(headers))
    t.setHorizontalHeaderLabels(headers)
    t.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
    t.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
    t.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
    t.setShowGrid(False)
    t.setVerticalScrollMode(QTableWidget.ScrollMode.ScrollPerPixel)
    t.verticalScrollBar().setSingleStep(max(12, height // 2))
    t.setWordWrap(False)
    t.verticalHeader().hide()
    t.verticalHeader().setDefaultSectionSize(height)
    t.horizontalHeader().setDefaultAlignment(
        Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft
    )
    t.horizontalHeader().setMinimumSectionSize(24)
    t.horizontalHeader().setHighlightSections(False)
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


def bind_row_check(table):
    """Space acts on the current row, even when the focus is on its text column."""
    shortcut = QShortcut(QKeySequence("Space"), table)
    shortcut.setContext(Qt.ShortcutContext.WidgetShortcut)
    shortcut.setAutoRepeat(False)

    def toggle():
        row = table.currentRow()
        if row < 0 or table.isRowHidden(row) or table.isColumnHidden(0):
            return
        item = table.item(row, 0)
        if (
            item is None
            or item.data(Qt.ItemDataRole.CheckStateRole) is None
            or not item.flags() & Qt.ItemFlag.ItemIsEnabled
            or not item.flags() & Qt.ItemFlag.ItemIsUserCheckable
        ):
            return
        on = item.checkState() == Qt.CheckState.Checked
        item.setCheckState(Qt.CheckState.Unchecked if on else Qt.CheckState.Checked)

    shortcut.activated.connect(toggle)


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


def fit_to_screen(widget):
    """Reserve the taskbar and native window frame on scaled Windows desktops."""
    screen = widget.screen()
    if screen:
        area = screen.availableGeometry()
        width = min(widget.width(), max(widget.minimumWidth(), area.width() - 20))
        height = min(widget.height(), max(widget.minimumHeight(), area.height() - 46))
        widget.resize(width, height)


class Panel(QDialog):
    def __init__(self, parent, title, width=610, height=0):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.workspace_page = False
        self.box = QVBoxLayout(self)
        self.box.setSpacing(14)
        self.box.setContentsMargins(24, 22, 24, 22)
        self.headline = label(title, "title")
        self.headline.ensurePolished()
        self.headline.setText(
            self.headline.fontMetrics().elidedText(title, Qt.TextElideMode.ElideMiddle, width - 52)
        )
        self.headline.setToolTip(title)
        self.headline.setAccessibleName(title)
        self.box.addWidget(self.headline)
        if height:
            host = parent
            while host and host.parentWidget():
                host = host.parentWidget()
            if host and host.isVisible() and host.height() >= 540:
                height = min(height, max(520, host.height() - 36))
                if height < 600:
                    self.box.setSpacing(9)
                    self.box.setContentsMargins(20, 16, 20, 16)
            self.resize(width, height)
        else:
            self.setMinimumWidth(width)

    def use_page_layout(self):
        """Align the embedded tools with the library, keeping dialogs independent."""
        self.workspace_page = True
        self.fit_page()

    def fit_page(self):
        small = self.height() < 700
        left, right = (20, 20) if self.width() < 904 else (26, 24)
        self.box.setContentsMargins(left, 14 if small else 22, right, 8 if small else 12)
        self.box.setSpacing(7 if small else 11)
        if hasattr(self, "density_toggle"):
            self.density_toggle.setText("" if self.width() < 940 else "紧凑")

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.workspace_page:
            self.fit_page()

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


class DirectoryCheck(QCheckBox):
    """Keep both ends of a long Windows path visible without sideways scrolling."""

    def __init__(self, root):
        super().__init__()
        self.description = root["name"] + "    " + root["path"]
        self.setAccessibleName(self.description)
        self.setToolTip(root["path"])
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setText(self.description.replace("&", "&&"))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        text = self.fontMetrics().elidedText(
            self.description, Qt.TextElideMode.ElideMiddle, max(0, self.width() - 32)
        )
        self.setText(text.replace("&", "&&"))

    def hitButton(self, point):
        return self.rect().contains(point)


class DirectoryChecks(QWidget):
    def __init__(self, roots: dict, selected=()):
        super().__init__()
        self.setObjectName("destinations")
        self.setStyleSheet("QWidget#destinations {background:white;}")
        self.checks = {}
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        for rid, root in roots.items():
            cb = DirectoryCheck(root)
            cb.setChecked(rid in selected)
            box.addWidget(cb)
            self.checks[rid] = cb
        if not roots:
            box.addWidget(label("没有可写的技能目录，请先到「平台目录」添加。", "muted", True))

    def selected(self):
        return [k for k, c in self.checks.items() if c.isChecked()]
