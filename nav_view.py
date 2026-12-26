"""The panel at the far left: a tree of the instances, and a search box above it."""
from PyQt6.QtCore import QEvent, Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import (QApplication, QHeaderView, QLabel, QLineEdit, QMenu, QStackedWidget,
                             QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

import search
from model import K, Module, _children

_DATA = Qt.ItemDataRole.UserRole


class _Tree(QTreeWidget):
    """The instances. The children of an item are read when it is first opened."""

    def __init__(self, colors):
        super().__init__(uniformRowHeights=True)
        self.colors, self.design = colors, None
        self.setHeaderLabels(["Instance", "Module"])
        self.setFrameShape(QTreeWidget.Shape.NoFrame)
        self.header().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.header().resizeSection(0, 150)
        self.itemExpanded.connect(self._fill)

    def show_design(self, design):
        same = self._open_paths() if self.design else []
        self.clear()
        self.design = design
        for top in design.tops:
            self.addTopLevelItem(self._item(top.symbol, top.path))
        if len(design.tops) == 1:
            self.topLevelItem(0).setExpanded(True)
        for path in same:                        # after a reload
            item = self.find(path)
            if item:
                item.setExpanded(True)

    def _open_paths(self):
        out, todo = [], [self.topLevelItem(i) for i in range(self.topLevelItemCount())]
        while todo:
            item = todo.pop()
            if item.isExpanded():
                out.append(item.data(0, _DATA).path)
                todo += [item.child(i) for i in range(item.childCount())]
        return sorted(out, key=len)

    def _item(self, symbol, name):
        known = symbol.kind == K.Instance
        item = QTreeWidgetItem([name, symbol.definition.name if known else symbol.definitionName])
        place = search.Place(symbol.hierarchicalPath, symbol)
        item.setData(0, _DATA, place)
        item.setToolTip(0, place.path)
        item.setForeground(1, self.colors["dim"])
        if not known:
            item.setForeground(0, self.colors["dim"])
            item.setToolTip(1, "No source found for this module")
        elif next(_children(symbol.body), None) is not None:
            item.setChildIndicatorPolicy(QTreeWidgetItem.ChildIndicatorPolicy.ShowIndicator)
        return item

    def _fill(self, item):
        place = item.data(0, _DATA)
        if item.childCount() or place.symbol.kind != K.Instance:
            return
        start = len(place.path) + 1
        item.addChildren([self._item(s, s.hierarchicalPath[start:])
                          for s in _children(place.symbol.body)])

    def find(self, path):
        """The item of an instance, reading the tree down to it, or None."""
        items = [self.topLevelItem(i) for i in range(self.topLevelItemCount())]
        while items:
            for item in items:
                here = item.data(0, _DATA).path
                if path == here:
                    return item
                if path.startswith(here + "."):
                    self._fill(item)
                    items = [item.child(i) for i in range(item.childCount())]
                    break
            else:
                return None
        return None


class NavView(QWidget):
    place_chosen = pyqtSignal(object)             # search.Place, from the tree
    entry_chosen = pyqtSignal(object)             # search.Entry
    source_wanted = pyqtSignal(object)            # model.Module, from the context menu
    schematic_wanted = pyqtSignal(object)         # model.Module, from the context menu

    def __init__(self, colors):
        super().__init__()
        self.colors = colors
        self.finder, self.near = None, ""
        self.box = QLineEdit(placeholderText="Find module, instance or signal",
                             clearButtonEnabled=True)
        self.box.setToolTip("Part of a name; * and ? are wildcards. With a dot, part of a path:"
                            " u_tx.busy")
        self.tree = _Tree(colors)
        self.results = QTreeWidget(rootIsDecorated=False, uniformRowHeights=True)
        self.results.setHeaderLabels(["Name", "Kind", "In"])
        self.results.setFrameShape(QTreeWidget.Shape.NoFrame)
        self.count = QLabel()
        self.count.setContentsMargins(8, 3, 8, 3)
        found = QWidget()
        column = QVBoxLayout(found)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        column.addWidget(self.results, 1)
        column.addWidget(self.count)
        self.pages = QStackedWidget()
        self.pages.addWidget(self.tree)
        self.pages.addWidget(found)
        column = QVBoxLayout(self)
        column.setContentsMargins(6, 6, 0, 0)
        column.setSpacing(6)
        column.addWidget(self.box)
        column.addWidget(self.pages, 1)

        self.timer = QTimer(self, singleShot=True, interval=120)
        self.timer.timeout.connect(self.search)
        self.box.textChanged.connect(self._typed)
        for view in (self.tree, self.results):
            view.itemClicked.connect(self._choose)
            view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            view.customContextMenuRequested.connect(
                lambda pos, v=view: self._show_menu(v, pos))
        for w in (self.box, self.tree, self.results):
            w.installEventFilter(self)

    def show_design(self, design):
        self.finder = search.Finder(design)
        self.tree.show_design(design)
        if self.box.text():
            self.search()

    def select(self, path):
        """Mark the instance that the window shows. Does not count as choosing it."""
        self.near = path
        item = self.tree.find(path) if path else None
        self.tree.setCurrentItem(item)
        if item:
            self.tree.scrollToItem(item)

    def focus_search(self):
        self.show()
        self.box.setFocus()
        self.box.selectAll()

    # ---- searching
    def _typed(self, text):
        if text.strip():
            self.timer.start()
        else:
            self.timer.stop()
            self.pages.setCurrentIndex(0)

    def search(self):
        self.timer.stop()
        text = self.box.text().strip()
        self.results.clear()
        if self.finder is None or not text:
            return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            entries, total = self.finder.find(text, self.near)
        finally:
            QApplication.restoreOverrideCursor()
        for e in entries:
            self.results.addTopLevelItem(self._result(e))
        if entries:
            self.results.setCurrentItem(self.results.topLevelItem(0))
        self.results.resizeColumnToContents(0)
        self.results.setColumnWidth(0, min(self.results.columnWidth(0), 170))
        self.results.resizeColumnToContents(1)
        self.count.setText("Nothing found" if not total else f"{total} found"
                           + (f", showing {len(entries)}" if total > len(entries) else ""))
        self.pages.setCurrentIndex(1)

    def _result(self, e):
        more = f" and {len(e.places) - 1} more" if len(e.places) > 1 else ""
        if not e.places:
            where = "not used in the design"
        elif e.kind == search.SIGNAL or e.places[0].path == e.name:
            where = e.places[0].path
        elif e.definition is not None:
            where = e.places[0].path
        else:
            where = e.places[0].path[:-len(e.name) - 1]
        item = QTreeWidgetItem([e.name, e.kind, where + more])
        item.setData(0, _DATA, e)
        item.setForeground(1, self.colors["dim"])
        full = f"{where}.{e.name}" if e.kind == search.SIGNAL else \
            e.places[0].path if e.places else e.name
        for column in range(3):
            item.setToolTip(column, f"{full} ({e.module}){more}")
        return item

    # ---- choosing
    def _choose(self, item, _=None):
        data = item.data(0, _DATA)
        (self.place_chosen if isinstance(data, search.Place) else self.entry_chosen).emit(data)

    def eventFilter(self, widget, event):
        if event.type() != QEvent.Type.KeyPress:
            return False
        key = event.key()
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if widget is self.box and self.box.text().strip() and self.timer.isActive():
                self.search()
            view = self.tree if widget is self.tree else self.results
            searching = widget is not self.box or self.pages.currentIndex() == 1
            if searching and view.currentItem():
                self._choose(view.currentItem())
            return True
        if key == Qt.Key.Key_Escape and widget is not self.tree and self.box.text():
            self.box.clear()
            return True
        if key == Qt.Key.Key_Down and widget is self.box:
            view = self.pages.currentIndex() and self.results or self.tree
            view.setFocus()
            if view is self.results:             # its first row is marked already
                below = view.itemBelow(view.currentItem()) if view.currentItem() else None
                if below:
                    view.setCurrentItem(below)
            return True
        return False

    def menu_for(self, item):
        data = item.data(0, _DATA)
        place = data if isinstance(data, search.Place) else data.places[0] if data.places else None
        menu = QMenu(self)
        if place and place.symbol.kind == K.Instance:
            module = Module(self.finder.design, place.symbol)
            menu.addAction("Show RTL", lambda: self.source_wanted.emit(module))
            if not place.symbol.isInterface:
                menu.addAction("Show schematic", lambda: self.schematic_wanted.emit(module))
        if place:
            path = place.path
            if isinstance(data, search.Entry) and data.kind == search.SIGNAL:
                path += "." + data.name
            menu.addAction("Copy path", lambda: QApplication.clipboard().setText(path))
        return menu

    def _show_menu(self, view, pos):
        item = view.itemAt(pos)
        if item:
            menu = self.menu_for(item)
            if menu.actions():
                menu.exec(view.viewport().mapToGlobal(pos))
