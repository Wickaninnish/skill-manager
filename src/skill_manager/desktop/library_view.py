"""Presentation helpers for the desktop skill list."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QRect, Qt
from PySide6.QtGui import QColor, QFont, QKeySequence, QPainter, QShortcut
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QStyle,
    QStyledItemDelegate,
    QWidget,
)

from .widgets import AMBER, INK, MUTED, SELECTED_ROW, TEAL, button, icon, label, line, skill_symbol


class SelectAll(QCheckBox):
    """The first column is fixed, so the header and row checkboxes stay aligned."""

    def __init__(self, table):
        super().__init__()
        self.setAccessibleName("全选当前结果")
        self.setToolTip("全选或取消勾选当前筛选结果")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(22, 24)
        layout = QHBoxLayout(table.horizontalHeader().viewport())
        layout.setContentsMargins(6, 0, 0, 0)
        layout.addWidget(self, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addStretch()
        self.partial = False

    def sync(self, count, total):
        self.setChecked(bool(total) and count == total)
        self.partial = 0 < count < total
        self.update()

    def hitButton(self, point):
        return self.rect().contains(point)

    def paintEvent(self, event):
        painter = QPainter(self)
        paint_check(painter, self.rect(), self.isChecked(), self.partial, self.hasFocus())


def paint_check(painter, area, checked, partial=False, focus=False):
    rect = QRect(0, 0, 15, 15)
    rect.moveCenter(area.center())
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(QColor(TEAL if checked or partial or focus else "#a8b7c7"))
    painter.setBrush(QColor(TEAL if checked or partial else "#ffffff"))
    painter.drawRoundedRect(rect, 4, 4)
    if checked:
        icon("check", "white").paint(painter, rect.adjusted(1, 1, -1, -1))
    elif partial:
        painter.fillRect(rect.adjusted(3, 7, -3, -6), QColor("white"))
    if focus:
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QColor(TEAL))
        painter.drawRoundedRect(rect.adjusted(-2, -2, 2, 2), 5, 5)


class SkillCell(QStyledItemDelegate):
    """Keep model text, accessible descriptions and tooltips intact when painting."""

    def paint(self, painter, option, index):
        painter.save()
        rect = option.rect
        painter.setClipRect(rect)
        selected = option.state & QStyle.StateFlag.State_Selected
        if selected:
            painter.fillRect(rect, QColor(SELECTED_ROW))
        elif option.state & QStyle.StateFlag.State_MouseOver:
            painter.fillRect(rect, QColor("#f4f9fa"))
        painter.setPen(QColor("#edf1f4"))
        painter.drawLine(rect.bottomLeft(), rect.bottomRight())
        if index.column() == 0:
            if selected:
                painter.fillRect(rect.left(), rect.top(), 3, rect.height() - 1, QColor(TEAL))
            checked = index.data(Qt.ItemDataRole.CheckStateRole) == Qt.CheckState.Checked.value
            paint_check(painter, rect, checked)
        elif index.column() == 2:
            self.paint_name(painter, option, index)
        else:
            self.paint_status(painter, option, index)
        painter.restore()

    def editorEvent(self, event, model, option, index):
        # A click anywhere in the first column toggles exactly the visible group.
        if index.column() == 0 and event.type() == QEvent.Type.MouseButtonRelease:
            if event.button() == Qt.MouseButton.LeftButton and option.rect.contains(
                event.position().toPoint()
            ):
                role = Qt.ItemDataRole.CheckStateRole
                current = index.data(role) == Qt.CheckState.Checked.value
                state = Qt.CheckState.Unchecked if current else Qt.CheckState.Checked
                return model.setData(index, state.value, role)
        return super().editorEvent(event, model, option, index)

    @staticmethod
    def paint_name(painter, option, index):
        pkg = index.data(Qt.ItemDataRole.UserRole)
        if not pkg:
            return
        rect = option.rect
        sources = index.data(Qt.ItemDataRole.UserRole + 1)
        grouped = sources > 1
        symbol, ink, _ = skill_symbol(pkg.name, grouped)
        dense = rect.height() < 50
        size = 18 if dense else 22
        tile = QRect(rect.left() + 6, rect.center().y() - size // 2, size, size)
        icon(symbol, ink).paint(painter, tile)
        area = rect.adjusted(14 + size, 0, -12, 0)
        subtitle = index.data(Qt.ItemDataRole.UserRole + 2) or pkg.description or "暂无说明"
        font = QFont(option.font)
        if dense:
            if grouped and option.widget.isColumnHidden(4):
                count = f"{sources} 份来源"
                font.setPixelSize(12)
                painter.setFont(font)
                painter.setPen(QColor(MUTED))
                painter.drawText(
                    area, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, count
                )
                area.adjust(0, 0, -painter.fontMetrics().horizontalAdvance(count) - 10, 0)
            lines = [(pkg.name, 0, 13, QFont.Weight.Medium, INK)]
        else:
            lines = [
                (pkg.name, -10, 14, QFont.Weight.DemiBold, INK),
                (subtitle, 10, 12, QFont.Weight.Normal, MUTED),
            ]
        for value, dy, size, weight, fg in lines:
            font.setPixelSize(size)
            font.setWeight(weight)
            painter.setFont(font)
            painter.setPen(QColor(fg))
            mode = Qt.TextElideMode.ElideMiddle if dy <= 0 else Qt.TextElideMode.ElideRight
            text = painter.fontMetrics().elidedText(
                " ".join(value.split()), mode, max(0, area.width())
            )
            painter.drawText(area.translated(0, dy), Qt.AlignmentFlag.AlignVCenter, text)

    @staticmethod
    def paint_status(painter, option, index):
        text = index.data() or "—"
        area = option.rect.adjusted(6, 0, -4, 0)
        font = QFont(option.font)
        font.setPixelSize(12)
        painter.setFont(font)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if index.column() == 6:
            active = text in ("已启用", "部分启用")
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(TEAL if active else "#9eacbc"))
            painter.drawEllipse(area.left(), area.center().y() - 3, 7, 7)
            painter.setPen(QColor("#365f5a" if active else MUTED))
            area.adjust(13, 0, 0, 0)
        elif text != "—":
            warning = index.data(Qt.ItemDataRole.ForegroundRole).color() == QColor(AMBER)
            ink, bg = (AMBER, "#fff0da") if warning else ("#42649d", "#eaf1ff")
            width = min(area.width(), painter.fontMetrics().horizontalAdvance(text) + 35)
            chip = QRect(area.left(), area.center().y() - 12, width, 25)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(bg))
            painter.drawRoundedRect(chip, 6, 6)
            icon("alert" if warning else "info", ink).paint(
                painter, chip.left() + 7, chip.top() + 5, 15, 15
            )
            painter.setPen(QColor(ink))
            area = chip.adjusted(27, 0, -6, 0)
        else:
            painter.setPen(QColor("#b9c5d0"))
        painter.drawText(
            area,
            Qt.AlignmentFlag.AlignVCenter,
            painter.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, area.width()),
        )


class SourceName(QStyledItemDelegate):
    @staticmethod
    def describe(item, name, path, home, version=""):
        display = (
            "~/" + path.relative_to(home).as_posix() if path.is_relative_to(home) else str(path)
        )
        item.setData(Qt.ItemDataRole.UserRole, (name, version, display))
        item.setData(Qt.ItemDataRole.AccessibleTextRole, f"{name}  {version}  {path}")
        item.setToolTip(f"{name}\n{path}")
        return display

    def paint(self, painter, option, index):
        data = index.data(Qt.ItemDataRole.UserRole)
        if not data:
            super().paint(painter, option, index)
            return
        painter.save()
        area = option.rect
        painter.setClipRect(area)
        if option.state & QStyle.StateFlag.State_Selected:
            painter.fillRect(area, QColor(SELECTED_ROW))
        elif option.state & QStyle.StateFlag.State_MouseOver:
            painter.fillRect(area, QColor("#f4f9fa"))
        painter.setPen(QColor("#edf1f4"))
        painter.drawLine(area.bottomLeft(), area.bottomRight())
        title, version, path = data
        if area.width() >= 225:
            symbol, ink, _ = skill_symbol(title)
            icon(symbol, ink).paint(painter, QRect(area.left() + 6, area.center().y() - 10, 20, 20))
            area = area.adjusted(28, 0, 0, 0)
        area = area.adjusted(6, 0, -10, 0)
        font = QFont(option.font)
        title += "    ·    " + version if version else ""
        lines = [(title, 0, 13, 600, INK)]
        if area.height() >= 44 and path:
            lines = [(title, -10, 13, 600, INK), (path, 10, 12, 400, MUTED)]
        for text, y, size, weight, fg in lines:
            font.setPixelSize(size)
            font.setWeight(QFont.Weight(weight))
            painter.setFont(font)
            painter.setPen(QColor(fg))
            painter.drawText(
                area.translated(0, y),
                Qt.AlignmentFlag.AlignVCenter,
                painter.fontMetrics().elidedText(text, Qt.TextElideMode.ElideMiddle, area.width()),
            )
        painter.restore()


def set_row_height(grid, height):
    if grid.verticalHeader().defaultSectionSize() == height:
        return
    top = max(0, grid.rowAt(0))
    current = grid.currentIndex()
    visible = current.isValid() and grid.visualRect(current).intersects(grid.viewport().rect())
    grid.verticalHeader().setDefaultSectionSize(height)
    # Qt does not update embedded row buttons when only the default size changes.
    grid.doItemsLayout()
    grid.verticalScrollBar().setSingleStep(height // 2)
    if grid.rowCount():
        grid.scrollTo(grid.model().index(top, 0), grid.ScrollHint.PositionAtTop)
        if visible:
            grid.scrollTo(current)


def density_button(panel, window, apply):
    """Share the library's density for this session without saving project settings."""
    toggle = button("紧凑", lambda: change(toggle.isChecked()), "preview", "density")
    toggle.setCheckable(True)
    toggle.setAccessibleName("紧凑列表")

    def change(dense):
        if hasattr(window, "density_toggle") and window.dense != dense:
            window.density_toggle.setChecked(dense)
            window.toggle_density()
        toggle.setIcon(icon("density", TEAL if dense else MUTED))
        text = "恢复标准行高" if dense else "切换为紧凑列表"
        toggle.setToolTip(text + "    Ctrl+Shift+L")
        apply(dense)

    toggle.setChecked(getattr(window, "dense", False))
    change(toggle.isChecked())
    shortcut = QShortcut(QKeySequence("Ctrl+Shift+L"), panel)
    shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
    shortcut.activated.connect(lambda: toggle.click() if toggle.isVisible() else None)
    return toggle


class RowSteps(QWidget):
    """Change only the current row in a list with a separate evidence pane."""

    def __init__(self, grid, noun):
        super().__init__()
        self.grid = grid
        self.position = label("", "numberInList")
        self.previous = button("", lambda: self.move_row(-1), "stepSkill", "up")
        self.following = button("", lambda: self.move_row(1), "stepSkill", "down")
        for btn, verb in ((self.previous, "上一"), (self.following, "下一")):
            btn.setAccessibleName(verb + noun)
            btn.setToolTip(btn.accessibleName())
        row = line(self.position, self.previous, self.following)
        row.setSpacing(2)
        row.setContentsMargins(0, 0, 0, 0)
        self.setLayout(row)
        grid.currentCellChanged.connect(self.sync)
        self.sync()

    def sync(self, *_):
        i, total = self.grid.currentRow(), self.grid.rowCount()
        self.setVisible(total > 1 and i >= 0)
        self.position.setText(f"{i + 1} / {total}")
        self.previous.setEnabled(i > 0)
        self.following.setEnabled(0 <= i < total - 1)

    def move_row(self, delta):
        i = self.grid.currentRow() + delta
        if 0 <= i < self.grid.rowCount():
            self.grid.setCurrentCell(i, max(0, self.grid.currentColumn()))


def batch_bar(*controls):
    bar = QFrame()
    bar.setObjectName("batch")
    row = line(*controls)
    row.setContentsMargins(10, 5, 6, 5)
    row.setSpacing(5)
    bar.setLayout(row)
    return bar
