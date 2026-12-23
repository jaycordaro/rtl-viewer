from pathlib import Path

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

import sv_viewer

SOC = Path(__file__).resolve().parent.parent / "examples" / "soc"


@pytest.fixture(scope="session")
def app():
    return QApplication.instance() or QApplication([])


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


def test_missing_module_shows_its_use(window, tmp_path):
    (tmp_path / "t.sv").write_text("module t(input logic c);\n\n  ghost u (.c);\nendmodule\n")
    window.open([str(tmp_path)])
    click(window, "u")
    assert window.source.editor.textCursor().block().text() == "  ghost u (.c);"
