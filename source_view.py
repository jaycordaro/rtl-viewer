"""The right pane: a read-only RTL file with line numbers and SystemVerilog colouring."""
import re
from pathlib import Path

from PyQt6.QtCore import QRect, QSize, Qt
from PyQt6.QtGui import (QFont, QFontDatabase, QKeySequence, QPainter, QShortcut,
                         QSyntaxHighlighter, QTextCharFormat, QTextCursor, QTextFormat)
from PyQt6.QtWidgets import (QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QTextEdit,
                             QVBoxLayout, QWidget)

_KEYWORDS = """alias always always_comb always_ff always_latch and assert assign assume automatic
begin bit break buf byte case casex casez cell class const constraint continue cover covergroup
coverpoint deassign default defparam disable do edge else end endcase endclass endclocking
endfunction endgenerate endgroup endinterface endmodule endpackage endprimitive endprogram
endproperty endsequence endtask enum event export extends extern final for force foreach forever
fork forkjoin function generate genvar if iff import initial inout input inside int integer
interface join join_any join_none local localparam logic longint modport module nand negedge new
nor not null or output package packed parameter posedge primitive priority program property
protected pure rand randc real ref reg release repeat return sequence shortint shortreal signed
static string struct super supply0 supply1 task this time timeprecision timeunit tri tri0 tri1
type typedef union unique unique0 unsigned var virtual void wait wand while wire with wor xnor
xor""".split()

_TOKENS = re.compile(
    r"(?P<comment>//.*)|(?P<open>/\*)|(?P<string>\"(?:\\.|[^\"\\])*\")"
    r"|(?P<directive>`\w+|\$\w+)"
    r"|(?P<number>\b\d[\d_]*\s*'[sS]?[bodhBODH]\s*[\da-fA-FxXzZ_?]+|'[sS]?[bodhBODH][\da-fA-FxXzZ_?]+"
    r"|'[01xXzZ]\b|\b\d[\d_.]*(?:[munpf]?s)?\b)"
    r"|(?P<keyword>\b(?:" + "|".join(_KEYWORDS) + r")\b)|\w+")


class _Highlighter(QSyntaxHighlighter):
    def __init__(self, document, colors):
        super().__init__(document)
        self.formats = {}
        for name in ("comment", "string", "directive", "number", "keyword"):
            f = QTextCharFormat()
            f.setForeground(colors[name])
            self.formats[name] = f

    def highlightBlock(self, text):
        self.setCurrentBlockState(0)
        pos = 0
        if self.previousBlockState() == 1:
            pos = self._comment(text, 0, 0)
        while m := _TOKENS.search(text, pos):
            if m.lastgroup == "open":
                pos = self._comment(text, m.start(), m.end())
                continue
            if m.lastgroup:
                self._mark(text, m.start(), m.end(), m.lastgroup)
            pos = m.end()

    def _comment(self, text, start, search_from):
        end = text.find("*/", search_from)
        if end < 0:
            self.setCurrentBlockState(1)
            end = len(text)
        else:
            end += 2
        self._mark(text, start, end, "comment")
        return end

    def _mark(self, text, start, end, name):
        # Qt counts UTF-16 units, Python counts characters.
        def units(s):
            return len(s) if s.isascii() else len(s.encode("utf-16-le", "replace")) // 2
        first = units(text[:start])
        self.setFormat(first, units(text[start:end]), self.formats[name])


class _Numbers(QWidget):
    def __init__(self, editor):
        super().__init__(editor)
        self.editor = editor

    def sizeHint(self):
        return QSize(self.editor.number_width(), 0)

    def paintEvent(self, event):
        self.editor.paint_numbers(event)


class _Editor(QPlainTextEdit):
    def __init__(self, colors):
        super().__init__()
        self.colors = colors
        self.setReadOnly(True)
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        font = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        font.setPointSizeF(max(font.pointSizeF(), 12))
        self.setFont(font)
        self.setTabStopDistance(4 * self.fontMetrics().horizontalAdvance(" "))
        self.setStyleSheet(f"QPlainTextEdit {{ background: {colors['editor'].name()};"
                           f" color: {colors['text'].name()}; border: none; }}")
        self.numbers = _Numbers(self)
        self.blockCountChanged.connect(self._resize_margin)
        self.updateRequest.connect(self._scrolled)
        self._resize_margin()

    def number_width(self):
        digits = max(3, len(str(self.blockCount())))
        return self.fontMetrics().horizontalAdvance("0") * digits + 18

    def _resize_margin(self, *_):
        self.setViewportMargins(self.number_width(), 0, 0, 0)

    def _scrolled(self, rect, dy):
        if dy:
            self.numbers.scroll(0, dy)
        else:
            self.numbers.update(0, rect.y(), self.numbers.width(), rect.height())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        r = self.contentsRect()
        self.numbers.setGeometry(QRect(r.left(), r.top(), self.number_width(), r.height()))

    def paint_numbers(self, event):
        p = QPainter(self.numbers)
        p.fillRect(event.rect(), self.colors["canvas"])
        p.setPen(self.colors["dim"])
        p.setFont(self.font())
        block = self.firstVisibleBlock()
        top = self.blockBoundingGeometry(block).translated(self.contentOffset()).top()
        while block.isValid() and top <= event.rect().bottom():
            height = self.blockBoundingRect(block).height()
            p.drawText(QRect(0, round(top), self.numbers.width() - 9, round(height)),
                       Qt.AlignmentFlag.AlignRight, str(block.blockNumber() + 1))
            top += height
            block = block.next()


class SourceView(QWidget):
    def __init__(self, colors):
        super().__init__()
        self.colors = colors
        self.file = None
        self.title = QLabel()
        self.title.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.title.setMinimumWidth(1)
        self.find = QLineEdit(placeholderText="Find in file")
        self.find.setMaximumWidth(180)
        self.find.setClearButtonEnabled(True)
        self.find.returnPressed.connect(self._find_next)
        self.editor = _Editor(colors)
        self.highlighter = _Highlighter(self.editor.document(), colors)
        bar = QHBoxLayout()
        bar.setContentsMargins(10, 6, 10, 6)
        bar.addWidget(self.title, 1)
        bar.addWidget(self.find)
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        column.addLayout(bar)
        column.addWidget(self.editor)
        QShortcut(QKeySequence.StandardKey.Find, self, self._focus_find)
        self.clear()

    def clear(self):
        self.file = None
        self.editor.setPlainText("")
        self.editor.setExtraSelections([])
        self.title.setText("Click an RTL module to see its source")
        self.title.setToolTip("")

    def show_file(self, file, line, title):
        """Show a whole file, scrolled to `line`, with that line marked."""
        if file != self.file:
            try:
                text = Path(file).read_text(encoding="utf-8", errors="replace")
            except OSError as e:
                self.clear()
                self.title.setText(f"Cannot read {file}: {e.strerror}")
                return
            self.file = file
            self.editor.setPlainText(text)
        self.title.setText(f"<b>{title}</b> &nbsp; {Path(file).name}:{line}")
        self.title.setToolTip(file)
        block = self.editor.document().findBlockByNumber(line - 1)
        cursor = QTextCursor(block)
        self.editor.setTextCursor(cursor)
        self.editor.verticalScrollBar().setValue(max(0, line - 3))
        self.editor.horizontalScrollBar().setValue(0)
        mark = QTextEdit.ExtraSelection()
        mark.cursor = cursor
        mark.format.setBackground(self.colors["band"])
        mark.format.setProperty(QTextFormat.Property.FullWidthSelection, True)
        self.editor.setExtraSelections([mark])

    def _focus_find(self):
        self.find.setFocus()
        self.find.selectAll()

    def _find_next(self):
        if self.find.text() and not self.editor.find(self.find.text()):
            self.editor.moveCursor(QTextCursor.MoveOperation.Start)
            self.editor.find(self.find.text())
