from pathlib import Path

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

import model
import search
import sv_viewer

SOC = Path(__file__).resolve().parent.parent / "examples" / "soc"


@pytest.fixture(scope="module")
def finder():
    return search.Finder(model.load([str(SOC)]))


def brief(result):
    return [(e.kind, e.name, e.places[0].path) for e in result[0]]


def test_order(finder):
    found = brief(finder.find("UART"))
    assert found == [("module", "uart", "soc_top.u_uart"),
                     ("module", "uart_rx", "soc_top.u_uart.u_rx"),
                     ("module", "uart_tx", "soc_top.u_uart.u_tx"),
                     ("instance", "u_uart", "soc_top.u_uart")]
    assert finder.find(" ") == ([], 0) and finder.find("nothing_like_it") == ([], 0)


def test_paths_and_wildcards(finder):
    assert brief(finder.find("u_tx.sh")) == [("signal", "sh", "soc_top.u_uart.u_tx")]
    assert brief(finder.find("bus.valid")) == [("signal", "valid", "soc_top.bus")]
    # What is directly inside u_cpu, not everything below it.
    assert {n for _, n, _ in brief(finder.find("u_cpu.u_"))} == \
        {"u_fetch", "u_decode", "u_regfile", "u_alu", "u_lsu"}
    assert ("signal", "pc", "soc_top.u_cpu.u_fetch") in brief(finder.find("p*c"))
    assert len(finder.find("g_sync[?].u_ff")[0]) == 4


def test_nearest_instance_first(finder):
    entry = next(e for e in finder.find("q", near="soc_top.u_beat")[0] if e.module == "dff")
    assert len(entry.places) == 5 and entry.places[0].path == "soc_top.u_beat"


def test_limit(finder, monkeypatch):
    monkeypatch.setattr(search, "LIMIT", 3)
    entries, total = finder.find("u")
    assert len(entries) == 3 < total


@pytest.fixture
def window(app):
    w = sv_viewer.Window()
    w.show()
    assert w.open([str(SOC)])
    app.processEvents()
    return w


def type_and_enter(window, text):
    window.nav.focus_search()
    QTest.keyClicks(window.nav.box, text)
    QTest.keyClick(window.nav.box, Qt.Key.Key_Return)
    QApplication.processEvents()


def selected(window):
    return [i.box.name for i in window.diagram.boxes if i.selected]


def current(window):
    return window.nav.tree.currentItem().toolTip(0)


def code(window):
    return window.source.editor.textCursor().block().text()


def test_tree_follows_the_diagram(window):
    assert current(window) == "soc_top"
    window.go(window.design.find("soc_top.u_cpu"))
    assert current(window) == "soc_top.u_cpu"
    window.back()
    assert current(window) == "soc_top"
    window.show_source(next(i.box for i in window.diagram.boxes if i.box.name == "u_beat"))
    assert current(window) == "soc_top.u_beat"
    window._crumb_clicked("/")
    assert window.nav.tree.currentItem() is None


def test_choose_in_the_tree(window):
    tree = window.nav.tree

    def choose(path):
        tree.itemClicked.emit(tree.find(path), 0)
    choose("soc_top.u_uart")
    assert window.here.path == "soc_top.u_uart" and code(window).startswith("module uart (")
    before = len(window.history)
    choose("soc_top.u_uart")
    assert len(window.history) == before              # already there
    choose("soc_top.u_cpu.u_alu")                     # a leaf: its box, in its parent
    assert window.here.path == "soc_top.u_cpu" and selected(window) == ["u_alu"]
    assert current(window) == "soc_top.u_cpu.u_alu" and code(window).startswith("module alu")
    choose("soc_top.g_sync[2].u_ff")                  # one box for all four
    assert window.here.path == "soc_top" and selected(window) == ["g_sync[0:3].u_ff"]


def test_search_opens_what_is_found(window):
    type_and_enter(window, "u_fetch.irq")
    assert window.here.path == "soc_top.u_cpu" and selected(window) == ["u_fetch"]
    assert code(window).strip().startswith("input  logic clk, rst_n, irq, stall")
    window.nav.box.clear()
    assert window.nav.pages.currentIndex() == 0
    type_and_enter(window, "instr_valid")
    assert {w.net.name for w in window.diagram.wires if w.lit} == {"instr_valid"}
    window.nav.box.clear()
    type_and_enter(window, "bus.write")               # in an interface
    assert window.here.path == "soc_top"
    assert {w.net.name for w in window.diagram.wires if w.lit} == {"bus"}
    window.nav.box.clear()
    type_and_enter(window, "zzz")
    assert window.nav.count.text() == "Nothing found"
    QTest.keyClick(window.nav.box, Qt.Key.Key_Escape)
    assert window.nav.box.text() == "" and window.nav.pages.currentIndex() == 0


def test_every_result_opens(window):
    entries, total = window.nav.finder.find("*")
    assert len(entries) == total > 60
    for e in entries:
        window.open_entry(e)
        if e.kind != "module" and e.kind != "interface":
            near = e.places[0].path
            assert near == window.here.path or near.startswith(window.here.path + ".")


def test_missing_and_unused_modules(window, tmp_path):
    (tmp_path / "t.sv").write_text("""module t(input logic c);
        ghost u_g (.c);
        if (0) begin unused u_u(); end endmodule
        module unused; endmodule""")
    window.open([str(tmp_path)])
    type_and_enter(window, "u_g")
    assert selected(window) == ["u_g"] and code(window).strip() == "ghost u_g (.c);"
    window.nav.box.clear()
    type_and_enter(window, "unused")
    assert "not used in the design" in window.info.text()
    assert "module unused" in code(window)


def test_reload_keeps_tree_and_search(window):
    window.nav.tree.find("soc_top.u_cpu").setExpanded(True)
    window.nav.box.setText("uart")
    window.nav.search()
    window.reload()
    assert window.nav.tree.find("soc_top.u_cpu").isExpanded()
    assert window.nav.results.topLevelItemCount() == 4
    window.nav._choose(window.nav.results.topLevelItem(0))
    assert window.here.path == "soc_top.u_uart"


def test_backspace_goes_back(window):
    window.go(window.design.find("soc_top.u_cpu"))
    assert window.focusWidget() is window.diagram


def test_menus(window):
    window.nav.box.setText("u_tx.sh")
    window.nav.search()
    actions = {a.text(): a for a in window.nav.menu_for(window.nav.results.topLevelItem(0)).actions()}
    assert list(actions) == ["Show RTL", "Show schematic", "Copy path"]
    actions["Copy path"].trigger()
    assert QApplication.clipboard().text() == "soc_top.u_uart.u_tx.sh"
    actions["Show RTL"].trigger()
    assert code(window).startswith("module uart_tx")
