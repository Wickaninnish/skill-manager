"""Selectable, read-only evidence. Insert all untrusted content as literal text."""

from PySide6.QtGui import QColor, QFont, QTextBlockFormat, QTextCharFormat, QTextCursor, QTextOption
from PySide6.QtWidgets import QTextEdit


class EvidenceView(QTextEdit):
    def __init__(self):
        super().__init__()
        self.setReadOnly(True)
        self.headings = {}
        self.setAcceptRichText(False)
        self.setAccessibleName("证据与说明")
        # Keep words and closing punctuation together, even next to a long file path.
        self.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        self.setTabChangesFocus(True)
        self.setObjectName("evidenceText")

    def present(self, sections):
        self.clear()
        self.headings.clear()
        self.setUpdatesEnabled(False)
        cursor = QTextCursor(self.document())
        try:
            for heading, content in sections:
                if not content:
                    continue
                if heading:
                    self._insert(cursor, heading, True)
                    self.headings[heading] = cursor.blockNumber()
                self._insert(cursor, content, False, heading)
            cursor.movePosition(QTextCursor.MoveOperation.Start)
            self.setTextCursor(cursor)
        finally:
            self.setUpdatesEnabled(True)

    def jump(self, heading):
        if heading in self.headings:
            block = self.document().findBlockByNumber(self.headings[heading])
            top = self.document().documentLayout().blockBoundingRect(block).top()
            self.verticalScrollBar().setValue(max(0, int(top) - 6))

    @staticmethod
    def _insert(cursor, value, title, heading=""):
        block = QTextBlockFormat()
        block.setLineHeight(124, QTextBlockFormat.LineHeightTypes.ProportionalHeight.value)
        if title and cursor.position():
            block.setTopMargin(12)
        if title:
            block.setBottomMargin(3)
        style = QTextCharFormat()
        style.setForeground(QColor("#14675f" if title else "#1f3046"))
        if heading.startswith("原文 ·"):
            style.setForeground(QColor("#8e382b"))
            style.setBackground(QColor("#fcece7"))
        elif heading.startswith(("建议替换为", "追加到 SKILL.md", "建议正文")):
            style.setForeground(QColor("#134f47"))
            style.setBackground(QColor("#dcf3ea"))
        style.setFontWeight(QFont.Weight.DemiBold if title else QFont.Weight.Normal)
        if cursor.position():
            cursor.insertBlock(block, style)
        else:
            cursor.setBlockFormat(block)
        cursor.insertText(value, style)
