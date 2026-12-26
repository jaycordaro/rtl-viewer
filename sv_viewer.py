#!/usr/bin/env python3
"""Browse a SystemVerilog codebase as block diagrams.

    python sv_viewer.py [folder, .sv/.v files or .f file lists] [-D NAME[=VALUE]] [-I DIR]
"""
import argparse
import html
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path

from PyQt6.QtCore import QProcess, Qt
from PyQt6.QtGui import QAction, QKeySequence
from PyQt6.QtWidgets import (QApplication, QCheckBox, QDialog, QFileDialog, QLabel,
                             QMainWindow, QMessageBox, QPlainTextEdit, QPushButton, QSplitter, QToolBar,
                             QVBoxLayout, QWidget)

import asm_link
import model
import search
import theme
import tracing
import yosys_link
from diagram import Diagram
from nav_view import NavView
from netlist import Netlist
from source_index import SourceIndex
from source_view import SourceView
from trace_view import TraceView


@dataclass
class Schematic:
    """What the diagram shows instead of a module's block diagram."""
    module: model.Module
    netlist: Netlist
    note: str = ""
    around: str = ""                 # the signal, if only the logic around it is shown
    keys: list = field(default_factory=list)     # its nets
    boxes: list = field(default_factory=list)    # the memory, if it is one


class Window(QMainWindow):
    def __init__(self, defines=(), incdirs=()):
        super().__init__()
        self.defines, self.incdirs = defines, incdirs
        self.paths, self.design = [], None
        self.here = None                 # Module being shown; None is the list of top modules
        self.schematic = None            # Schematic of that module, if that is what is shown
        self.history = []                # (here, schematic)
        self.netlists = {}               # module path -> (Netlist, note)
        self._then = None                # what to show when Yosys is ready
        self.report = ""
        self.colors = theme.colors(self.palette())

        self.diagram = Diagram(self.colors)
        self.source = SourceView(self.colors)
        self.crumbs = QLabel()
        self.crumbs.setContentsMargins(10, 6, 10, 6)
        self.crumbs.linkActivated.connect(self._crumb_clicked)
        left = QWidget()
        column = QVBoxLayout(left)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        column.addWidget(self.crumbs)
        column.addWidget(self.diagram, 1)
        split = QSplitter()
        self.nav = NavView(self.colors)
        self.nav.place_chosen.connect(self.open_place)
        self.nav.entry_chosen.connect(self.open_entry)
        self.nav.source_wanted.connect(self._show_module)
        self.nav.schematic_wanted.connect(self.show_schematic)
        split.addWidget(self.nav)
        split.addWidget(left)
        self.source.word_clicked.connect(self.click_word)
        self.source.fill_menu = self._word_menu
        self.traces = TraceView(self.source.editor.font())
        self.traces.chosen.connect(self.show_hit)
        right = QSplitter(Qt.Orientation.Vertical)
        right.addWidget(self.source)
        right.addWidget(self.traces)
        right.setStretchFactor(0, 3)
        right.setStretchFactor(1, 2)
        split.addWidget(right)
        for i, stretch in enumerate((0, 3, 2)):
            split.setStretchFactor(i, stretch)
        split.setSizes([260, 740, 460])
        self.setCentralWidget(split)

        self.diagram.box_clicked.connect(self.click)
        self.diagram.source_wanted.connect(self.show_source)
        self.diagram.use_wanted.connect(self.show_use)
        self.diagram.asm_wanted.connect(self.show_asm)
        self.diagram.trace_wanted.connect(self.trace)
        self.diagram.schematic_wanted.connect(lambda box: self.show_schematic(box.target))
        self.diagram.logic_wanted.connect(self._net_logic)
        self.compiler = yosys_link.Compiler(self)
        self.compiler.done.connect(self._compiled)
        self.compiler.failed.connect(self._not_compiled)
        self.diagram.can_show_asm = lambda: asm_link.find() is not None
        self._build_toolbar()
        self.info = QLabel()
        self.info.setMinimumWidth(1)
        self.statusBar().addWidget(self.info, 1)
        self.diagram.message.connect(self.info.setText)
        self.stop = QPushButton("Stop Yosys", flat=True)
        self.stop.clicked.connect(self._stop_yosys)
        self.stop.hide()
        self.statusBar().addPermanentWidget(self.stop)
        self.problems = QPushButton(flat=True)
        self.problems.clicked.connect(self._show_problems)
        self.problems.hide()
        self.statusBar().addPermanentWidget(self.problems)

        self.setWindowTitle("SV Viewer")
        self.crumbs.setText("Open a folder that contains SystemVerilog files")
        self.resize(1460, 860)
        self.diagram.setFocus()                  # not the search box, so that Backspace goes back

    def _build_toolbar(self):
        bar = QToolBar(movable=False)
        bar.setContextMenuPolicy(Qt.ContextMenuPolicy.PreventContextMenu)
        self.addToolBar(bar)

        def action(text, slot, *keys, tip=""):
            a = QAction(text, self)
            a.triggered.connect(lambda: slot())
            a.setShortcuts([QKeySequence(k) for k in keys])
            a.setToolTip(tip + (f" ({a.shortcut().toString(QKeySequence.SequenceFormat.NativeText)})"
                                if keys else ""))
            bar.addAction(a)
            return a

        action("Open folder", self.open_folder, QKeySequence.StandardKey.Open,
               tip="Read every .sv and .v file below a folder")
        action("Open files", self.open_files, "Ctrl+Shift+O",
               tip="Read chosen source files or a .f file list")
        self.reload_action = action("Reload", self.reload, "Ctrl+R", tip="Read the files again")
        bar.addSeparator()
        self.back_action = action("Back", self.back, "Ctrl+[", "Backspace",
                                  tip="Previous diagram")
        self.up_action = action("Up", self.up, "Ctrl+Up", tip="Enclosing module")
        bar.addSeparator()
        self.nav_action = action("Hierarchy", lambda: self.nav.setVisible(self.nav.isHidden()),
                                 "Ctrl+B", tip="Show or hide the hierarchy and search")
        action("Find", self.nav.focus_search, "Ctrl+P", "Ctrl+Shift+F",
               tip="Find a module, instance or signal")
        bar.addSeparator()
        action("Fit", self.diagram.fit, "Ctrl+0", tip="Fit the diagram in the window")
        action("Zoom in", lambda: self.diagram.zoom(1.25), "Ctrl+=", "Ctrl++", tip="Zoom in")
        action("Zoom out", lambda: self.diagram.zoom(0.8), "Ctrl+-", tip="Zoom out")
        bar.addSeparator()
        self.clocks = QCheckBox("Clocks and resets", checked=True)
        self.clocks.setToolTip("Draw nets whose name looks like a clock or a reset")
        self.arrays = QCheckBox("Expand arrays")
        self.arrays.setToolTip("Draw every instance of a generate loop or instance array")
        for box in (self.clocks, self.arrays):
            box.toggled.connect(lambda _: self.draw())
            bar.addWidget(box)
        self._update_actions()

    # ---- loading
    def open_folder(self):
        start = str(Path(self.paths[0]).parent) if self.paths else ""
        folder = QFileDialog.getExistingDirectory(self, "Open RTL folder", start)
        if folder:
            self.open([folder])

    def open_files(self):
        files, _ = QFileDialog.getOpenFileNames(self, "Open RTL files", "",
                                                "SystemVerilog (*.sv *.v *.f)")
        if files:
            self.open(files)

    def open(self, paths):
        design = self._load(paths)
        if design is None:
            return False
        self.paths, self.history, self.schematic = paths, [], None
        self.source.clear()
        # With one top module, start inside it.
        only = design.tops[0] if len(design.tops) == 1 else None
        self.here = only if only and only.has_submodules() else None
        self._use(design)
        return True

    def reload(self):
        design = self._load(self.paths)
        if design is None:
            return
        # Stay in the same place, or in the closest enclosing module that still exists.
        shown, self.schematic = self.schematic, None
        path, here = self.here.path if self.here else "", None
        while path and here is None:
            here = design.find(path)
            path = path.rpartition(".")[0]
        self.here = here
        self.history = [(m and design.find(m.path), None) for m, s in self.history if s is None]
        self.source.clear()
        self._use(design)
        if shown and here and here.path == shown.module.path:
            if not here.has_submodules():        # its block diagram says nothing
                self.here = self._parent(here)
                self.draw()
            paths = [p for k in shown.keys for p in shown.netlist.nets[k].paths]
            paths += [p for b in shown.boxes for p in b.paths]
            self.show_schematic(here, shown.around if paths else "", paths, remember=False)

    def _load(self, paths):
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            return model.load(paths, self.defines, self.incdirs)
        except (model.LoadError, OSError, RuntimeError) as e:
            error = str(e)
        finally:
            QApplication.restoreOverrideCursor()
        QMessageBox.warning(self, "Could not open the design", error)
        return None

    def _use(self, design):
        self.design, self.tracer = design, tracing.Tracer(design)
        self.index = SourceIndex(design)
        self._stop_yosys()
        self.netlists = {}
        self.nav.show_design(design)
        self.traces.clear()              # its rows refer to the old design
        count, self.report = design.problems()
        self.problems.setText(f"{count} problem{'s' * (count != 1)} in the source")
        self.problems.setVisible(count > 0)
        self.setWindowTitle(f"SV Viewer: {Path(self.paths[0]).name}")
        self.draw()
        self.info.setText(f"Read {len(design.files)} files")

    def _show_problems(self):
        dialog = QDialog(self, windowTitle="Problems reported by slang")
        dialog.resize(900, 500)
        text = QPlainTextEdit(self.report, readOnly=True)
        text.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        text.setFont(self.source.editor.font())
        QVBoxLayout(dialog).addWidget(text)
        dialog.exec()

    # ---- moving around
    def click(self, box):
        if box.kind == "hier":
            self.go(box.target)
        elif box.kind == "unresolved":
            self.show_use(box)
        elif box.kind in ("reg", "gate"):
            self.diagram.select(box.id)
            if box.where:
                self.show_use(box)
            else:
                self.info.setText("Made by Yosys when it simplified the logic; no line in the source")
        else:
            self.show_source(box)

    def go(self, module, schematic=None):
        self.history.append((self.here, self.schematic))
        self.here, self.schematic = module, schematic
        self.draw()

    def back(self):
        if self.history:
            self.here, self.schematic = self.history.pop()
            self.draw()

    def up(self):
        if self.here:
            self.go(self._parent(self.here))

    def _parent(self, module):
        return self._parent_of(module.path)

    def _parent_of(self, path):
        while "." in path:                   # generate blocks are path steps but not modules
            path = path.rpartition(".")[0]
            found = self.design.find(path)
            if found:
                return found
        return None

    def show_source(self, box):
        file, line, _ = box.target.source()
        self.source.show_file(file, line, html.escape(box.module), box.target)
        self.diagram.select(box.id)
        self.nav.select(box.target.path)

    def show_use(self, box):
        note = {"unresolved": "no source found for ", "reg": "", "gate": ""}.get(
            box.kind, "instance of ")
        self.source.show_file(*box.where, html.escape(note + box.module), self.here)
        self.diagram.select(box.id)

    def trace(self, name, symbols, direction):
        """List what drives or reads a signal; go there at once if it is a single place."""
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            result = self.tracer.trace(symbols, direction)
        finally:
            QApplication.restoreOverrideCursor()
        self.traces.show_result(name, direction, result)

    def show_hit(self, hit):
        """Show one place found by a trace: its line, and the diagram it belongs to."""
        module = hit.module
        self._reveal(module, [hit.signal], hit.box)
        self.source.show_file(*hit.where, html.escape(module.module), module)
        self.info.setText(f"{html.escape(hit.kind)} in {html.escape(module.path)}")

    def _reveal(self, module, signals, box=None):
        """Open the diagram that shows a module's signals and highlight them there.

        `box`: path of an instance in the module to select. Returns whether a signal is drawn."""
        if self.schematic and self.here.path == module.path:
            return self.diagram.reveal(signals, box)
        if box:
            here = module
        elif module.symbol.isInterface or not module.has_submodules():
            here, box = self._parent(module), module.path
        else:
            here = module
        if self.schematic or (here and here.path) != (self.here and self.here.path):
            self.go(here)
        if box:
            self.nav.select(box)
        return self.diagram.reveal(signals, box)

    # ---- from the hierarchy and the search
    def _show_module(self, module):
        file, line, _ = module.source()
        self.source.show_file(file, line, html.escape(module.module), module)

    def open_place(self, place):
        """Open an instance, or show the box of one that has nothing to open."""
        module = place.module(self.design)
        if module is None:                       # no source: show where it is used
            self._reveal(self._parent_of(place.path), [], place.path)
            self.source.show_file(*self.design.locate(place.symbol.location),
                                  html.escape(f"no source found for {place.symbol.definitionName}"),
                                  self.here)
            return
        if module.symbol.isInterface:            # a wire
            self._reveal(self._parent(module), [module.path])
        elif not module.has_submodules():
            self._reveal(module, [])
        elif self.schematic or self.here is None or self.here.path != module.path:
            self.go(module)
        self.nav.select(module.path if not module.symbol.isInterface else self.here.path)
        self._show_module(module)
        self.info.setText(html.escape(module.path))

    def open_entry(self, entry):
        """Open what a search found, in the instance nearest to the one shown."""
        if not entry.places:
            file, line, _ = self.design.extent(entry.definition)
            self.source.show_file(file, line, html.escape(entry.name))
            self.info.setText(f"{html.escape(entry.name)} is not used in the design")
            return
        place = entry.places[0]
        if entry.kind != search.SIGNAL:
            self.open_place(place)
            return
        module = place.module(self.design)
        symbols = self.index.signals(module, entry.name)
        drawn = self._reveal(module, [f"{place.path}.{entry.name}"])
        for s in symbols[:1]:
            self.source.show_file(*self.design.locate(s.location), html.escape(entry.module), module)
        self.info.setText(f"<b>{html.escape(entry.name)}</b>: signal in {html.escape(module.path)}"
                          + ("" if drawn else ", not drawn as a wire in this diagram"))

    # ---- from the source to the diagram
    def _name(self, word):
        """What a Word in the source stands for, or None."""
        if self.design is None or self.source.file is None:
            return None
        module = self.index.module_at(self.source.file, word.line, self.source.module)
        if module is None:
            return None
        return self.index.name_at(module, self.source.file, word.line, word.column, word.text,
                                  word.member)

    def click_word(self, word, to_declaration=False):
        """Highlight the signal or instance in the diagram, or go to its declaration."""
        name = self._name(word)
        if name is None:
            return
        if to_declaration:
            self.show_declaration(name)
            return
        self.source.mark_word(word)
        self.source.module = name.module
        where = f"in {html.escape(name.module.path)}"
        text = f"<b>{html.escape(name.text)}</b>"
        if name.box and not name.symbols:
            self._reveal(name.module, [], name.box)
            self.info.setText(f"{text}: instance {where}")
        elif name.symbols:
            # A variable of a block can have the path of a module signal, but is not that signal.
            paths = [s.hierarchicalPath for s in name.symbols
                     if not s.parentScope.isProceduralContext]
            drawn = self._reveal(name.module, paths, name.box)
            if not drawn and not name.box and self.here and self.here.path == name.module.path:
                self.diagram.select(model.LOGIC)
            self.info.setText(f"{text}: signal {where}" + (
                "" if drawn else ", not drawn as a wire in this diagram"))
        else:
            value = getattr(name.declared, "value", None)
            self.info.setText(f"{text}: constant {html.escape(str(value))} {where}")

    def show_declaration(self, name):
        file, line = self.design.locate(name.declared.location)
        self.source.show_file(file, line, "declaration of " + html.escape(name.declared.name),
                              name.module)

    def _word_menu(self, menu, word):
        name = self._name(word)
        if name is None:
            return
        if name.declared is not None:
            menu.addAction(f"Go to declaration of {word.text}", lambda: self.show_declaration(name))
        if name.symbols:
            full = f"{name.module.name}.{name.text}"
            for direction in (tracing.DRIVERS, tracing.LOADS):
                menu.addAction(f"Trace {direction} of {name.text}",
                               lambda d=direction: self.trace(full, name.symbols, d))
            paths = [s.hierarchicalPath for s in name.symbols
                     if not s.parentScope.isProceduralContext]
            if paths and not name.module.symbol.isInterface:
                menu.addAction(f"Show the logic around {name.text}",
                               lambda: self.show_schematic(name.module, name.text, paths))

    # ---- schematics
    def show_schematic(self, module, around="", paths=(), remember=True):
        """Show what a module becomes when Yosys compiles it.

        `around`: only the logic around this signal, which has the hierarchical `paths`.
        `remember`: whether Back returns to what is shown now."""
        self._then = around, list(paths), remember
        if module.path in self.netlists:
            self._open_schematic(module, *self._then)
            return
        self.info.setText(f"Compiling {html.escape(module.module)} with Yosys. "
                          "The first time after installing it can take longer")
        self.stop.show()
        self.compiler.start(module)

    def _stop_yosys(self):
        self.compiler.cancel()
        self.stop.hide()
        self.info.setText("")

    def _compiled(self, module, data, note):
        self.stop.hide()
        self.info.setText("")
        self.netlists[module.path] = Netlist(
            data, module, lambda name: self.index.signals(module, name),
            lambda file: yosys_link.source_file(self.design, file)), note
        self._open_schematic(module, *self._then)

    def _not_compiled(self, module, why):
        self.stop.hide()
        self.info.setText("")
        QMessageBox.information(self, f"No schematic of {module.module}", why)

    def _open_schematic(self, module, around, paths, remember):
        netlist, note = self.netlists[module.path]
        page = Schematic(module, netlist, note)
        if around:
            page.around = around
            page.keys, page.boxes = netlist.find(paths)
            if not page.keys and not page.boxes:
                QMessageBox.information(
                    self, f"No logic around {around}",
                    f"{around} is not in the schematic of {module.module}. It is constant, or "
                    "nothing uses it, so Yosys removed it.")
                return
        self._show_page(page, remember)

    def _show_page(self, page, remember=True):
        if self.source.module is None or self.source.module.path != page.module.path:
            file, line, _ = page.module.source()
            self.source.show_file(file, line, html.escape(page.module.module), page.module)
        if remember:
            self.go(page.module, page)
        else:
            self.here, self.schematic = page.module, page
            self.draw()

    def _net_logic(self, net):
        """Show the logic around a net of the diagram."""
        now = self.schematic
        if now:
            self._show_page(Schematic(now.module, now.netlist, now.note, net.name or "a wire",
                                      [net.key]))
        else:
            self.show_schematic(self.here, net.name, [s.hierarchicalPath for s in net.symbols])

    def closeEvent(self, event):
        self.compiler.cancel()
        super().closeEvent(event)

    def show_asm(self, box):
        """Open the module as a chart in asm2rtl, after checking that it can be converted."""
        folder, module = asm_link.find(), box.module
        try:
            wanted = asm_link.request(box.target)
        except OSError as e:
            QMessageBox.warning(self, "Cannot view as ASM + datapath", str(e))
            return
        check = QProcess(self)

        def finished(code, status):
            check.deleteLater()
            self.info.setText("")
            if code == 0 and status == QProcess.ExitStatus.NormalExit:
                # Detached: the chart stays open, with any edits, when this program quits.
                QProcess.startDetached(*asm_link.command(folder, wanted))
                self.info.setText(f"Opening {html.escape(module)} in asm2rtl")
            else:
                why = bytes(check.readAllStandardError()).decode(errors="replace").strip()
                QMessageBox.information(self, "Cannot view as ASM + datapath",
                                        why or "asm2rtl stopped without a message")

        def failed(error):
            if error == QProcess.ProcessError.FailedToStart:
                check.deleteLater()
                self.info.setText("")
                QMessageBox.warning(self, "Cannot start asm2rtl", check.errorString())

        check.finished.connect(finished)
        check.errorOccurred.connect(failed)
        self.info.setText(f"Converting {html.escape(module)}")
        check.start(*asm_link.command(folder, wanted, check=True))

    # ---- drawing
    def draw(self):
        if self.design is None:
            return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        text, page = "", self.schematic
        try:
            if page:
                complete = True
                if page.around:
                    contents, complete = page.netlist.around(page.keys, page.boxes)
                else:
                    contents = page.netlist.contents()
                count = len(contents.boxes)
                text = f"{count} cell{'s' * (count != 1)}" if complete else \
                    f"Only the nearest {count} cells"
                text = "; ".join(filter(None, [text if count else "", html.escape(page.note)]))
            elif self.here:
                contents = self.here.contents(self.arrays.isChecked())
            else:
                contents = model.tops_contents(self.design)
            self.diagram.show_contents(contents, self.clocks.isChecked())
        finally:
            QApplication.restoreOverrideCursor()
        self.info.setText(text)
        if page and page.keys:
            self.diagram.light_nets(page.keys)
        self.nav.select(self.here.path if self.here else "")
        self._update_crumbs()
        self._update_actions()

    def _update_crumbs(self):
        steps = [("", "Top modules")]
        here, trail = self.here, []
        while here:
            trail.append(here)
            here = self._parent(here)
        for m in reversed(trail):
            shown = m.path[len(steps[-1][0]) + 1:] if steps[-1][0] else m.path
            steps.append((m.path, f"{shown} ({m.module})"))
        if self.schematic:
            steps.append(("#schematic", "schematic"))
            if self.schematic.around:
                steps.append(("", f"logic around {self.schematic.around}"))
        links = [f'<a href="{html.escape(p) or "/"}">{html.escape(t)}</a>' for p, t in steps[:-1]]
        self.crumbs.setText(" &nbsp;›&nbsp; ".join(links + [f"<b>{html.escape(steps[-1][1])}</b>"]))

    def _crumb_clicked(self, path):
        if path == "#schematic":
            now = self.schematic
            self.go(now.module, Schematic(now.module, now.netlist, now.note))
        else:
            self.go(None if path == "/" else self.design.find(path))

    def _update_actions(self):
        self.reload_action.setEnabled(self.design is not None)
        self.back_action.setEnabled(bool(self.history))
        self.up_action.setEnabled(self.here is not None)


def main():
    p = argparse.ArgumentParser(description="Browse a SystemVerilog codebase as block diagrams.")
    p.add_argument("paths", nargs="*", help="folders, .sv/.v files or .f file lists")
    p.add_argument("-D", dest="defines", action="append", default=[], metavar="NAME[=VALUE]")
    p.add_argument("-I", dest="incdirs", action="append", default=[], metavar="DIR")
    args = p.parse_args()
    app = QApplication(sys.argv[:1])
    window = Window(args.defines, args.incdirs)
    window.show()
    if args.paths:
        window.open(args.paths)
    code = app.exec()
    # Leave without tearing down slang's object graph, which prints pages of leak warnings.
    sys.stdout.flush()
    os._exit(code)


if __name__ == "__main__":
    main()
