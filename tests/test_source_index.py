import re
from pathlib import Path

import pytest

import model
from source_index import SourceIndex

SOC = Path(__file__).resolve().parent.parent / "examples" / "soc"


class Code:
    """Looks up words by the text of their line."""

    def __init__(self, design, near=None):
        self.design, self.index = design, SourceIndex(design)
        self.near = design.find(near) if near else None

    def name(self, line_text, word, nth=0):
        for file in self.design.files:
            for number, line in enumerate(Path(file).read_text().splitlines(), 1):
                if line_text in line:
                    at = [m.start() for m in re.finditer(rf"\b{word}\b", line)][nth]
                    module = self.index.module_at(file, number, self.near)
                    return module and self.index.name_at(
                        module, file, number, len(line[:at].encode()) + 1, word,
                        line[:at].rstrip().endswith("."))
        raise AssertionError(f"no line has {line_text}")

    def paths(self, *args):
        name = self.name(*args)
        return name and [s.hierarchicalPath for s in name.symbols]


@pytest.fixture(scope="module")
def soc():
    return model.load([SOC])


def one(tmp_path, text, near=None):
    (tmp_path / "t.sv").write_text(text)
    return Code(model.load([tmp_path]), near)


def test_signals_ports_and_instances(soc):
    c = Code(soc)
    assert c.paths("pc <= irq", "irq") == ["soc_top.u_cpu.u_fetch.irq"]
    assert c.paths("pc <= irq", "pc") == ["soc_top.u_cpu.u_fetch.pc"]
    assert c.name("alu     u_alu", "u_alu").box == "soc_top.u_cpu.u_alu"
    # .op(uop.op): the port of the instance, then a field of the variable outside.
    assert c.paths("alu     u_alu", "op", 0) == ["soc_top.u_cpu.u_alu.op"]
    assert c.paths("alu     u_alu", "op", 1) == ["soc_top.u_cpu.uop"]
    assert c.paths("alu     u_alu", "a") == ["soc_top.u_cpu.a"]          # .a alone


def test_interface(soc):
    c = Code(soc)
    assert c.paths("assign bus.ready", "bus") == ["soc_top.bus"]
    assert c.paths("assign bus.ready", "ready") == ["soc_top.bus.ready"]
    assert c.paths("logic         valid", "valid") == ["soc_top.bus.valid"]


def test_constant_and_keyword(soc):
    c = Code(soc)
    name = c.name("ALU_SUB: y", "ALU_SUB")
    assert name.symbols == [] and soc.locate(name.declared.location)[0].endswith("soc_pkg.sv")
    assert c.name("pc <= irq", "pc") and c.name("end else if (!stall) begin", "begin") is None


def test_instance_nearest_to_where_you_are(soc):
    line = "if (!rst_n) q <="
    assert Code(soc, "soc_top.g_sync[2].u_ff").paths(line, "q") == ["soc_top.g_sync[2].u_ff.q"]
    assert Code(soc, "soc_top.u_beat").paths(line, "q") == ["soc_top.u_beat.q"]
    assert Code(soc, "soc_top.u_uart").name("pc <= irq", "pc").module.path == "soc_top.u_cpu.u_fetch"


def test_generate_loop_macro_and_unused_module(tmp_path):
    c = one(tmp_path, """`define INV(x) ~x
module unused(input logic a);
  assign b = a;
endmodule
module leaf(input logic i, output logic o);
  /* ü */ assign o = `INV(i);
endmodule
module t(input logic [1:0] i, output logic [1:0] o);
  if (0) begin unused n(.a(i[0])); end
  for (genvar g = 0; g < 2; g++) begin : gg
    logic w;
    assign w = i[g];
    leaf u(.i(w), .o(o[g]));
  end
endmodule""", "t.gg[1].u")
    assert c.paths("assign w", "w") == ["t.gg[0].w", "t.gg[1].w"]
    assert c.paths("`INV(i)", "i") == ["t.gg[1].u.i"]
    assert c.name("assign b = a", "a") is None


def test_local_variable(tmp_path):
    c = one(tmp_path, """module t(input logic clk); logic i;
  always @(posedge clk) begin automatic int k = 0;
    k++; end
  always @(posedge clk) begin automatic int i = 0;
    i--; end
endmodule""")
    assert c.name("k++", "k").symbols[0].parentScope.isProceduralContext
    assert c.name("i--", "i").symbols[0].parentScope.isProceduralContext
    assert not c.name("logic i", "i").symbols[0].parentScope.isProceduralContext
