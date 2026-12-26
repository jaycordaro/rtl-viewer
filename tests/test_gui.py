import re
from pathlib import Path

import pytest
from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtGui import QTextCursor
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

import sv_viewer
from layout import HEAD, ROW

SOC = Path(__file__).resolve().parent.parent / "examples" / "soc"


@pytest.fixture
def window(app):
    w = sv_viewer.Window()
    w.show()
    assert w.open([str(SOC)])
    app.processEvents()
    return w


def click(window, name):
    view = window.diagram
    item = next(i for i in view.boxes if i.box.name == name)
    pos = view.mapFromScene(item.mapToScene(item.shape().boundingRect().center()))
    QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=pos)
    QApplication.processEvents()


def names(window):
    return {i.box.name for i in window.diagram.boxes}


def test_click_through_to_rtl(window):
    click(window, "u_cpu")
    assert {"u_fetch", "u_decode", "u_regfile", "u_alu", "u_lsu"} == names(window)
    assert window.source.file is None
    click(window, "u_alu")
    assert Path(window.source.file).name == "cpu.sv"
    assert window.source.editor.textCursor().block().text().startswith("module alu")
    assert window.here.path == "soc_top.u_cpu"         # the diagram stays where it was
    window.back()
    assert "u_cpu" in names(window)


def test_click_logic_shows_enclosing_module(window):
    click(window, "RTL in this module")
    assert Path(window.source.file).name == "soc_top.sv"


def test_up_crumbs_reload(window):
    click(window, "u_uart")
    window.reload()
    assert window.here.path == "soc_top.u_uart"
    window.up()
    assert window.here.path == "soc_top"
    window._crumb_clicked("/")
    assert names(window) == {"soc_top"}
    click(window, "soc_top")
    assert "u_cpu" in names(window)


def test_options(window):
    before = len(window.diagram.wires)
    window.clocks.setChecked(False)
    assert len(window.diagram.wires) == before - 2      # clk and rst_n
    window.arrays.setChecked(True)
    assert "g_sync[3].u_ff" in names(window)


def test_hide_clocks_with_an_open_port(window, tmp_path):
    (tmp_path / "t.sv").write_text("""module sub(input logic clk, a, output logic y, z); endmodule
        module t(input logic clk, a, output logic y); sub u(.clk, .a, .y, .z()); endmodule""")
    window.open([str(tmp_path)])
    window.clocks.setChecked(False)
    assert {w.net.name for w in window.diagram.wires} == {"a", "y"}


def test_missing_module_shows_its_use(window, tmp_path):
    (tmp_path / "t.sv").write_text("module t(input logic c);\n\n  ghost u (.c);\nendmodule\n")
    window.open([str(tmp_path)])
    click(window, "u")
    assert window.source.editor.textCursor().block().text() == "  ghost u (.c);"


def menu(window, pos):
    return {a.text(): a for a in window.diagram.menu_at(pos).actions() if a.text()}


def pin_pos(window, box, pin):
    view = window.diagram
    item = next(i for i in view.boxes if i.box.name == box)
    for x, side in ((12, item.node.left), (item.node.width - 12, item.node.right)):
        for i, (p, _) in enumerate(side):
            if p.name == pin:
                return view.mapFromScene(item.mapToScene(x, (HEAD + i + 0.5) * ROW))


def lit(window):
    return {w.net.name for w in window.diagram.wires if w.lit}


def test_trace_from_pin_jumps_to_single_driver(window):
    click(window, "u_cpu")
    menu(window, pin_pos(window, "u_fetch", "irq"))["Trace drivers of u_fetch.irq"].trigger()
    assert window.here.path == "soc_top.u_uart"
    assert window.source.editor.textCursor().block().text().startswith("    assign irq")
    assert window.traces.isVisible() and window.traces.list.topLevelItemCount() == 1
    window.back()
    assert window.here.path == "soc_top.u_cpu"


def test_trace_from_wire_lists_and_reveals(window):
    view = window.diagram
    wire = next(w for w in view.wires if w.net.name == "bus")
    x1, y1, x2, y2 = wire.wire.lines[0]
    menu(window, view.mapFromScene((x1 + x2) / 2, (y1 + y2) / 2))["Trace loads of bus"].trigger()
    rows = [window.traces.list.topLevelItem(i) for i in
            range(window.traces.list.topLevelItemCount())]
    assert len(rows) > 1 and window.here.path == "soc_top"       # several: nothing moves yet
    row = next(r for r in rows if r.text(0) == "soc_top.u_cpu.u_lsu")
    window.traces.list.setCurrentItem(row)
    assert window.here.path == "soc_top.u_cpu"
    assert [i.box.name for i in view.boxes if i.selected] == ["u_lsu"]
    assert lit(window) == {"bus"}
    window.reload()
    assert not window.traces.isVisible()


def test_line_is_visible_when_the_list_opens(window):
    symbol = window.design.find("soc_top.u_cpu.u_lsu").symbol.body.lookupName("data")
    window.trace("data", [symbol], "loads")           # one place, near the end of cpu.sv
    QApplication.processEvents()
    editor = window.source.editor
    assert editor.textCursor().blockNumber() + 1 == 83
    assert editor.viewport().rect().contains(editor.cursorRect().center())


def test_reveal_collapsed_instance(window):
    symbol = window.design.find("soc_top.u_uart").symbol.body.lookupName("rxd")
    window.trace("rxd", [symbol], "drivers")
    window.traces.list.setCurrentItem(window.traces.list.topLevelItem(0))
    assert [i.box.name for i in window.diagram.boxes if i.selected] == ["g_sync[0:3].u_ff"]
    assert lit(window) == {"sync"}


def test_interface_traced_from_inside(window):
    click(window, "u_cpu")
    net = window.diagram.nets["bus"]
    window.trace("bus", net.symbols, "drivers")
    modules = {window.traces.list.topLevelItem(i).text(0)
               for i in range(window.traces.list.topLevelItemCount())}
    assert modules == {"soc_top.u_cpu.u_lsu", "soc_top.u_uart"}


def word_pos(window, line, word, nth=0):
    """Where a word is in the source pane, after scrolling there."""
    editor = window.source.editor
    block = editor.document().findBlockByNumber(line - 1)
    at = [m.start() for m in re.finditer(rf"\b{word}\b", block.text())][nth]
    cursor = QTextCursor(block)
    cursor.setPosition(block.position() + at)
    editor.setTextCursor(cursor)
    editor.ensureCursorVisible()
    QApplication.processEvents()
    return editor.cursorRect(cursor).center() + QPoint(3, 0)


def click_word(window, *where, modifier=Qt.KeyboardModifier.NoModifier):
    QTest.mouseClick(window.source.editor.viewport(), Qt.MouseButton.LeftButton, modifier,
                     word_pos(window, *where))
    QApplication.processEvents()


def selected(window):
    return [i.box.name for i in window.diagram.boxes if i.selected]


def test_click_source_highlights_in_diagram(window):
    click(window, "u_cpu")
    click(window, "u_alu")                              # shows cpu.sv
    click_word(window, 28, "irq")                       # in fetch: a port, so a wire here
    assert lit(window) == {"irq"} and selected(window) == ["u_fetch"]
    click_word(window, 28, "pc")                        # in fetch only
    assert lit(window) == set() and selected(window) == ["u_fetch"]
    assert "not drawn" in window.info.text()
    click_word(window, 12, "we")                        # the port of an instance
    assert lit(window) == {"uop"} and selected(window) == ["u_regfile"]
    click_word(window, 14, "u_alu")
    assert selected(window) == ["u_alu"] and lit(window) == set()
    assert window.here.path == "soc_top.u_cpu"


def test_click_source_opens_the_right_diagram(window):
    click(window, "RTL in this module")                 # soc_top.sv
    click(window, "u_uart")
    click_word(window, 10, "sync")
    assert window.here.path == "soc_top" and lit(window) == {"sync"}
    window.back()
    assert window.here.path == "soc_top.u_uart"


def test_source_menu_traces_a_leaf_signal(window):
    click(window, "u_cpu")
    click(window, "u_fetch")
    pos = word_pos(window, 28, "pc")
    actions = {a.text(): a for a in window.source.menu_at(pos).actions()}
    actions["Trace drivers of pc"].trigger()
    lines = [window.traces.list.topLevelItem(i).text(3)
             for i in range(window.traces.list.topLevelItemCount())]
    assert lines == ["cpu.sv:26", "cpu.sv:28"]


def test_declaration(window):
    click(window, "u_cpu")
    click(window, "u_alu")
    click_word(window, 64, "ALU_ADD", modifier=Qt.KeyboardModifier.ControlModifier)
    assert Path(window.source.file).name == "soc_pkg.sv"
    assert window.source.editor.textCursor().blockNumber() + 1 == 2


def test_word_at_ignores_blank_space_and_comments(window):
    click(window, "RTL in this module")
    editor = window.source.editor
    pos = word_pos(window, 10, "rxd")
    assert editor.word_at(pos).text == "rxd"
    assert editor.word_at(pos + QPoint(200, 0)) is None
    assert editor.word_at(word_pos(window, 1, "UART")) is None
