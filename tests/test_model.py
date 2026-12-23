from pathlib import Path

import pytest

import model

SOC = Path(__file__).resolve().parent.parent / "examples" / "soc"


def load(tmp_path, **files):
    for name, text in files.items():
        (tmp_path / f"{name}.sv").write_text(text)
    return model.load([tmp_path])


def boxes(contents):
    return {b.name: b for b in contents.boxes}


def pins(box):
    return {p.name: (p.dir, p.nets) for p in box.pins}


def test_example_hierarchy():
    d = model.load([SOC])
    assert d.problems()[0] == 0
    assert [t.path for t in d.tops] == ["soc_top"]
    top = boxes(d.tops[0].contents())
    assert {n: b.kind for n, b in top.items()} == {
        "g_sync[0:3].u_ff": "rtl", "u_cpu": "hier", "u_uart": "hier", "u_beat": "rtl",
        "RTL in this module": "logic"}
    assert pins(top["u_cpu"])["bus"] == ("out", ["bus"])
    assert pins(top["u_uart"])["bus"] == ("in", ["bus"])
    # Inside the UART the interface is known by its port name, also for the logic using it.
    uart = boxes(top["u_uart"].target.contents())
    assert pins(uart["RTL in this module"])["bus"][1] == ["bus"]


def test_expand_arrays():
    d = model.load([SOC])
    names = set(boxes(d.tops[0].contents(expand_arrays=True)))
    assert {f"g_sync[{i}].u_ff" for i in range(4)} <= names


def test_source_location():
    d = model.load([SOC])
    file, first, last = d.find("soc_top.u_cpu.u_alu").source()
    lines = Path(file).read_text().splitlines()
    assert lines[first - 1].startswith("module alu")
    assert lines[last - 1].startswith("endmodule")


def test_find_through_generate():
    assert model.load([SOC]).find("soc_top.g_sync[2].u_ff").module == "dff"
    assert model.load([SOC]).find("soc_top.nothing") is None


def test_missing_module(tmp_path):
    d = load(tmp_path, t="""module t(input logic clk, output logic z);
        vendor_pll u (.I(clk), .O(z)); endmodule""")
    box = boxes(d.tops[0].contents())["u"]
    assert box.kind == "unresolved" and box.module == "vendor_pll"
    assert pins(box) == {"I": ("in", ["clk"]), "O": ("out", ["z"])}
    assert d.problems()[0] == 1


def test_concatenation_part_select_and_open_port(tmp_path):
    d = load(tmp_path, t="""module t(input logic [7:0] a, b, output logic [3:0] x, y);
        s u (.i({a[3:0], b[7:4]}), .o({x, y}), .n()); endmodule
        module s(input logic [7:0] i, output logic [7:0] o, output logic n); endmodule""")
    assert pins(boxes(d.tops[0].contents())["u"]) == {
        "i": ("in", ["a", "b"]), "o": ("out", ["x", "y"]), "n": ("out", [])}


def test_local_variable_is_not_the_module_signal(tmp_path):
    d = load(tmp_path, t="""module t(input logic clk); logic i, q; s u(.i(i), .q(q));
        always @(posedge clk) begin automatic int i = 0; i++; end endmodule
        module s(input logic i, output logic q); endmodule""")
    assert "i" not in pins(boxes(d.tops[0].contents())["RTL in this module"])


def test_macro_defined_in_an_earlier_file(tmp_path):
    d = load(tmp_path, a_defs="`define W 8\n",
             b_top="module t(input logic [`W-1:0] a); endmodule")
    assert d.problems()[0] == 0


def test_file_list(tmp_path):
    (tmp_path / "rtl").mkdir()
    (tmp_path / "rtl" / "a.sv").write_text('`include "w.svh"\nmodule a(input logic [`W:0] x);'
                                           "\n`ifdef EXTRA\nb u();\n`endif\nendmodule")
    (tmp_path / "rtl" / "b.sv").write_text("module b; endmodule")
    (tmp_path / "inc").mkdir()
    (tmp_path / "inc" / "w.svh").write_text("`define W 3\n")
    (tmp_path / "all.f").write_text("// list\n+incdir+inc\n+define+EXTRA\nrtl/a.sv  rtl/b.sv\n"
                                    "rtl/gone.sv # comment\n")
    d = model.load([tmp_path / "all.f"])
    assert [t.path for t in d.tops] == ["a"] and d.tops[0].has_submodules()
    count, report = d.problems()
    assert count == 1 and "gone.sv" in report


def test_nothing_to_read(tmp_path):
    with pytest.raises(model.LoadError):
        model.load([tmp_path])
