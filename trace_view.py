"""The list below the source: what drives or reads a traced signal."""
import html
from pathlib import Path

from PyQt6.QtCore import QEvent, Qt, pyqtSignal
from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import (QApplication, QHBoxLayout, QHeaderView, QLabel, QToolButton,
                             QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

import tracing


class TraceView(QWidget):
    chosen = pyqtSignal(object)               # Hit

    def __init__(self, font):
        super().__init__()
        self.title = QLabel()
        self.title.setMinimumWidth(1)
        close = QToolButton(text="✕", autoRaise=True, toolTip="Close the list")
        close.clicked.connect(self.hide)
        self.list = QTreeWidget(rootIsDecorated=False, uniformRowHeights=True)
        self.list.setHeaderLabels(["Module", "Signal", "Kind", "Line", "Source"])
        self.list.header().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.list.setFrameShape(QTreeWidget.Shape.NoFrame)
        self.code_font = QFont(font)
        self.code_font.setPointSizeF(self.list.font().pointSizeF())
        self.list.currentItemChanged.connect(self._choose)
        self.list.itemClicked.connect(self._choose)       # again, after moving elsewhere
        bar = QHBoxLayout()
        bar.setContentsMargins(10, 4, 6, 4)
        bar.addWidget(self.title, 1)
        bar.addWidget(close)
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        column.addLayout(bar)
        column.addWidget(self.list)
        self.hide()

    def clear(self):
        self.list.blockSignals(True)
        self.list.clear()
        self.list.blockSignals(False)
        self.hide()

    def show_result(self, name, direction, result):
        self.clear()
        name, count = html.escape(name), len(result.hits)
        if not count:
            what = "Nothing drives" if direction == tracing.DRIVERS else "Nothing reads"
            self.title.setText(f"{what} <b>{name}</b>")
        else:
            some = "first " if result.truncated else ""
            self.title.setText(f"{direction.capitalize()} of <b>{name}</b> ({some}{count})")
        for h in result.hits:
            file, line = h.where
            item = QTreeWidgetItem([h.module.path, h.signal.rpartition(".")[2], h.kind,
                                    f"{Path(file).name}:{line}", h.text])
            item.setData(0, Qt.ItemDataRole.UserRole, h)
            item.setToolTip(1, h.signal)
            item.setFont(4, self.code_font)
            self.list.addTopLevelItem(item)
        for column in range(4):
            self.list.resizeColumnToContents(column)
        self.show()
        # Make room for the list now: the source pane scrolls to a line by its current height.
        QApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest.value)
        if count == 1:
            self.list.setCurrentItem(self.list.topLevelItem(0))

    def _choose(self, item, _=None):
        if item is not None:
            self.chosen.emit(item.data(0, Qt.ItemDataRole.UserRole))
