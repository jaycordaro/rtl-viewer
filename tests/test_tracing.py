from pathlib import Path

import pytest

import model
from tracing import DRIVERS, LOADS, Tracer

SOC = Path(__file__).resolve().parent.parent / "examples" / "soc"


def load(tmp_path, text):
    (tmp_path / "t.sv").write_text(text)
    d = model.load([tmp_path])
    errors = [line for line in d.problems()[1].splitlines() if "error:" in line]
    assert all("unknown module" in e for e in errors), errors
    return d


def trace(design, path, direction):
    """Trace a signal by its path; {(module path, kind, line text)}."""
    module, _, name = path.rpartition(".")
    symbol = design.find(module).symbol.body.lookupName(name)
    return {(h.module.path, h.kind, h.text) for h in Tracer(design).trace([symbol], direction).hits}


def places(design, path, direction):
    return {(m, k) for m, k, _ in trace(design, path, direction)}


@pytest.fixture(scope="module")
def soc():
    return model.load([SOC])


def test_up_and_down_through_ports(soc):
    # Fetch's irq goes up through the CPU to the top, then down into the UART.
    assert trace(soc, "soc_top.u_cpu.u_fetch.irq", DRIVERS) == {
        ("soc_top.u_uart", "assign", "assign irq       = rx_valid;")}
    assert places(soc, "soc_top.u_uart.irq", LOADS) == {("soc_top.u_cpu.u_fetch", "always_ff")}


def test_only_the_connected_bit(soc):
    assert places(soc, "soc_top.u_uart.rxd", DRIVERS) == {("soc_top.g_sync[3].u_ff", "always_ff")}
    assert places(soc, "soc_top.g_sync[0].u_ff.d", DRIVERS) == {("soc_top", "assign")}
    assert places(soc, "soc_top.g_sync[1].u_ff.q", LOADS) == {
        ("soc_top.g_sync[2].u_ff", "always_ff")}


def test_interface(soc):
    hits = Tracer(soc).trace([soc.tops[0].symbol.body.lookupName("bus")], DRIVERS).hits
    by_signal = {}
    for h in hits:
        by_signal.setdefault(h.signal, set()).add(h.module.path)
    cpu, uart = {"soc_top.u_cpu.u_lsu"}, {"soc_top.u_uart"}
    assert by_signal == {"soc_top.bus." + n: m for n, m in dict(
        valid=cpu, write=cpu, addr=cpu, wdata=cpu, ready=uart, rdata=uart).items()}


def test_top_level_ports(soc):
    assert places(soc, "soc_top.u_uart.u_rx.clk", DRIVERS) == {("soc_top", "top-level input")}
    assert ("soc_top", "top-level output") in places(soc, "soc_top.u_beat.q", LOADS)


def test_expression_in_a_port_connection(soc):
    assert places(soc, "soc_top.u_beat.d", DRIVERS) == {("soc_top", "port connection")}
    assert ("soc_top", "port connection") in places(soc, "soc_top.heartbeat", LOADS)


LEAF = "module leaf(input logic [3:0] i, output logic [3:0] o); assign o = i; endmodule\n"


def test_concatenation_and_selects(tmp_path):
    d = load(tmp_path, LEAF + """module t(input logic [7:0] a, output logic [0:7] z);
        logic [3:0] p, q, r; logic [1:0] hi, lo;
        leaf u0(.i(a[7:4]), .o({hi, lo}));
        leaf u1(.i({lo, 2'b00}), .o(z[4+:4]));
        leaf u2(.i(z[4:7]), .o(q));
        leaf u3(.i(z[0:3]), .o(r));
        assign z[0:3] = 4'h3;
        endmodule""")
    assert places(d, "t.hi", DRIVERS) == {("t.u0", "assign")}
    assert places(d, "t.lo", LOADS) == {("t.u1", "assign")}
    assert places(d, "t.hi", LOADS) == set()
    assert places(d, "t.u1.i", DRIVERS) == {("t.u0", "assign"), ("t", "port connection")}
    assert places(d, "t.u2.i", DRIVERS) == {("t.u1", "assign")}
    assert places(d, "t.u3.i", DRIVERS) == {("t", "assign")}


def test_struct_field_and_variable_index(tmp_path):
    d = load(tmp_path, """typedef struct packed {logic [3:0] a, b;} s_t;\n""" + LEAF + """
        module t(input logic [1:0] k); s_t s; logic [3:0] m [4]; logic [3:0] x, y;
        leaf ua(.i(4'd1), .o(s.a)); leaf ub(.i(s.b), .o(x));
        always_comb s.b = 4'd2;
        leaf um(.i(m[2]), .o(y));
        always_comb begin m[1] = 0; m[2] = 1; end
        logic [3:0] n [4]; leaf un(.i(n[2]), .o()); always_latch n[k] = 1;
        endmodule""")
    assert places(d, "t.ub.i", DRIVERS) == {("t", "always_comb")}
    assert len(trace(d, "t.um.i", DRIVERS)) == 1
    assert places(d, "t.un.i", DRIVERS) == {("t", "always_latch")}     # k may be 2


def test_width_mismatch(tmp_path):
    d = load(tmp_path, LEAF + """module t(input logic [1:0] n, input logic [7:0] w);
        logic [3:0] x, y; logic [7:0] v;
        leaf a(.i(n), .o(x)); leaf b(.i(v), .o(y));
        assign v[3:0] = 1; always_comb v[7:4] = 2; endmodule""")
    assert places(d, "t.a.i", DRIVERS) == {("t", "top-level input"), ("t", "port connection")}
    assert places(d, "t.b.i", DRIVERS) == {("t", "assign")}


def test_inout_unresolved_and_open_ports(tmp_path):
    d = load(tmp_path, """module pad(inout wire io, input logic en); assign io = en; endmodule
        module t(input logic en, output logic z); wire w; logic n;
        pad a(.io(w), .en(en)); pad b(.io(w), .en()); ghost g(.x(n)); assign z = n; endmodule""")
    assert places(d, "t.w", DRIVERS) == {("t.a", "assign"), ("t.b", "assign")}
    assert places(d, "t.a.io", DRIVERS) == {("t.a", "assign"), ("t.b", "assign")}
    assert places(d, "t.b.en", DRIVERS) == {("t", "not connected")}
    assert places(d, "t.n", DRIVERS) == {("t", "no source, direction unknown")}


def test_reads_and_writes(tmp_path):
    d = load(tmp_path, """module t(input logic clk); logic [3:0] c, i, m; logic u;
        always_ff @(posedge clk) c++;
        always @(posedge clk) begin automatic int i = 0; i++; end
        initial m = 0;
        always @(posedge clk) m += 1; endmodule""")
    assert places(d, "t.c", DRIVERS) == places(d, "t.c", LOADS) == {("t", "always_ff")}
    assert places(d, "t.i", DRIVERS) == set()                 # that i is another variable
    assert places(d, "t.m", DRIVERS) == {("t", "initial"), ("t", "always")}
    assert places(d, "t.m", LOADS) == {("t", "always")}
    assert places(d, "t.u", DRIVERS) == set()


def test_interface_array_through_two_levels(tmp_path):
    d = load(tmp_path, """interface b; logic v; modport m(output v); modport s(input v);
        endinterface
        module src(b.m x); assign x.v = 1; endmodule
        module mid(b.m x); src u(.x); endmodule
        module snk(b.s x, output logic o); assign o = x.v; endmodule
        module t(output logic [1:0] o); b bus[2](); for (genvar i = 0; i < 2; i++) begin : g
        mid m(.x(bus[i])); snk s(.x(bus[i]), .o(o[i])); end endmodule""")
    bus = next(iter(d.tops[0].symbol.body.lookupName("bus")))
    hits = Tracer(d).trace([bus], DRIVERS).hits
    assert [h.module.path for h in hits] == ["t.g[0].m.u"]
    assert [h.module.path for h in Tracer(d).trace([bus], LOADS).hits] == ["t.g[0].s"]


def test_limit(soc, monkeypatch):
    monkeypatch.setattr("tracing.LIMIT", 3)
    r = Tracer(soc).trace([soc.tops[0].symbol.body.lookupName("clk")], LOADS)
    assert r.truncated and len(r.hits) >= 3
