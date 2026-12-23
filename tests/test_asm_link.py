import json
import time
from pathlib import Path

import pytest
from PyQt6.QtWidgets import QApplication, QMessageBox

import asm_link
import model
import sv_viewer

FSM = """`include "last.svh"
module fsm import p::*; #(parameter int STEP = 1, parameter int UNUSED = 5) (input logic clk, rst_n, go, input logic [W-1:0] a,
                                  output logic [W-1:0] acc, output logic busy);
  typedef enum logic [1:0] {IDLE, RUN, DONE} state_t;
  state_t state;
  assign busy = state != IDLE;
  always_ff @(posedge clk or negedge rst_n)
    if (!rst_n) begin state <= IDLE; acc <= '0; end
    else case (state)
      IDLE: if (go) begin state <= RUN; acc <= a; end
      RUN: begin acc <= acc - W'(STEP); if (acc == `LAST) state <= DONE; end
      default: state <= IDLE;
    endcase
endmodule
"""


@pytest.fixture
def design(tmp_path):
    (tmp_path / "z_base.sv").write_text("package base; localparam int B = 4; endpackage")
    (tmp_path / "p.sv").write_text("package p; localparam int W = 2 * base::B; endpackage")
    (tmp_path / "inc").mkdir()
    (tmp_path / "inc" / "last.svh").write_text("`define LAST `END_VALUE\n")
    (tmp_path / "fsm.sv").write_text(FSM)
    (tmp_path / "plain.sv").write_text("module plain(input logic a, output logic b);"
                                       " assign b = a; endmodule")
    (tmp_path / "top.sv").write_text("""module top(input logic clk, rst_n, go, input logic [7:0] a,
        output logic [7:0] acc, output logic busy, q);
        fsm #(.STEP(3)) u_fsm (.*); plain u_plain (.a(go), .b(q)); ghost u_ghost (.clk); endmodule""")
    return tmp_path


@pytest.fixture
def window(app, design):
    w = sv_viewer.Window(defines=["END_VALUE=7"])
    w.show()
    assert w.open([str(design)])
    app.processEvents()
    return w


def box(window, name):
    return next(i.box for i in window.diagram.boxes if i.box.name == name)


def entries(window, name):
    return [a.text() for a in window.diagram.menu_for(box(window, name)).actions()]


def test_packages_come_first(design):
    files = model.load([design], ["END_VALUE=7"]).find("top.u_fsm").files()
    assert [Path(f).name for f in files] == ["z_base.sv", "p.sv", "fsm.sv"]


def test_find(tmp_path, monkeypatch):
    monkeypatch.setenv("ASM2RTL", str(tmp_path))
    assert asm_link.find() != tmp_path
    for name in ("asm2rtl.py", "rtl2asm.py"):
        (tmp_path / name).write_text("")
    assert asm_link.find() == tmp_path


def test_menu_entry_only_when_installed(window, monkeypatch):
    monkeypatch.setattr(asm_link, "find", lambda: None)
    assert "View as ASM + datapath" not in entries(window, "u_fsm")
    monkeypatch.setattr(asm_link, "find", lambda: Path("/somewhere"))
    assert "View as ASM + datapath" in entries(window, "u_fsm")
    assert "View as ASM + datapath" not in entries(window, "u_ghost")


needs_asm2rtl = pytest.mark.skipif(asm_link.find() is None, reason="asm2rtl is not installed")


def choose(window, name, monkeypatch):
    """Pick the menu entry; return the commands launched and the messages shown."""
    launched, shown = [], []
    monkeypatch.setattr(sv_viewer.QProcess, "startDetached",
                        staticmethod(lambda *a: launched.append(a)))
    monkeypatch.setattr(QMessageBox, "information", lambda *a: shown.append(a[2]))
    menu = window.diagram.menu_for(box(window, name))
    next(a for a in menu.actions() if a.text() == "View as ASM + datapath").trigger()
    for _ in range(1000):
        QApplication.processEvents()
        if launched or shown:
            break
        time.sleep(0.02)
    return launched, shown


@needs_asm2rtl
def test_state_machine_is_opened(window, monkeypatch):
    launched, shown = choose(window, "u_fsm", monkeypatch)
    assert len(launched) == 1 and not shown
    program, args = launched[0]
    assert "--check" not in args
    wanted = json.loads(args[2])
    assert wanted["module"] == "fsm" and wanted["params"] == {"STEP": "3"}
    assert wanted["defines"] == ["END_VALUE=7"]


def test_old_asm2rtl_is_reported(window, tmp_path, monkeypatch):
    old = tmp_path / "old"
    old.mkdir()
    (old / "asm2rtl.py").write_text("")
    (old / "rtl2asm.py").write_text("def convert_files(paths, module=None): pass")
    (old / "rtl_read.py").write_text("def load(paths, module=None): pass")
    monkeypatch.setenv("ASM2RTL", str(old))
    launched, shown = choose(window, "u_fsm", monkeypatch)
    assert not launched and "too old" in shown[0]


@needs_asm2rtl
def test_reason_is_shown_without_a_state_machine(window, monkeypatch):
    launched, shown = choose(window, "u_plain", monkeypatch)
    assert not launched
    assert len(shown) == 1 and "No state machine" in shown[0] and "leak" not in shown[0]
