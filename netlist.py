"""Turns the netlist Yosys writes for one module into boxes and nets for the diagram.

    netlist = Netlist(data, module, symbols, locate)     # data: the module in Yosys's JSON
    netlist.contents()                                   # all of it
    netlist.around(keys, boxes)                          # only the logic around some signals

In the JSON every bit has a number, and connections are lists of bits. Here a net is what one output
drives, so a pin that takes bits from several nets, or constants, is split into one pin for each. What
a wire cannot say is written on the pin: `B = sh[0]`, `A = 8'h80`.

No Qt in here.
"""
import re
from collections import defaultdict, deque
from dataclasses import dataclass, replace

from model import Box, Contents, Net, Pin

MAX_CELLS = 300              # drawn at once; more than this is unreadable
MAX_AROUND = 120             # cells around one signal

_REGISTER = re.compile(r"\$(_.*)?(\w*ff\w*|\w*latch\w*|sr)$", re.I)
_CLOCKING = {"CLK", "ARST", "CLR", "SET", "ALOAD", "clk"}      # not followed when looking for logic

# type: (title, second line)
_CELLS = {
    "add": ("+", "add"), "sub": ("−", "subtract"), "mul": ("×", "multiply"), "div": ("/", "divide"),
    "mod": ("%", "remainder"), "pow": ("**", "power"), "neg": ("−", "negate"), "pos": ("+", "extend"),
    "divfloor": ("/", "divide, round down"), "modfloor": ("%", "modulo"),
    "not": ("~", "invert"), "and": ("&", "and"), "or": ("|", "or"), "xor": ("^", "xor"),
    "xnor": ("~^", "xnor"),
    "reduce_and": ("&", "all bits set"), "reduce_or": ("|", "any bit set"),
    "reduce_xor": ("^", "parity"), "reduce_xnor": ("~^", "even parity"),
    "reduce_bool": ("≠ 0", "any bit set"),
    "logic_not": ("!", "not"), "logic_and": ("&&", "both"), "logic_or": ("||", "either"),
    "eq": ("==", "equal"), "ne": ("!=", "not equal"), "eqx": ("===", "equal"),
    "nex": ("!==", "not equal"), "lt": ("<", "A < B"), "le": ("<=", "A <= B"),
    "gt": (">", "A > B"), "ge": (">=", "A >= B"),
    "shl": ("<<", "shift left"), "shr": (">>", "shift right"),
    "sshl": ("<<<", "shift left"), "sshr": (">>>", "arithmetic shift right"),
    "shift": (">>", "shift right by B"), "shiftx": ("[ ]", "select from A at B"),
    "mux": ("mux", "S ? B : A"), "pmux": ("case", "part of B for the bit set in S, else A"),
    "bmux": ("[ ]", "select from A at S"), "tribuf": ("tri", "tri-state"),
}


def _number(text):
    return int(text, 2) if isinstance(text, str) and re.fullmatch("[01]+", text) else \
        text if isinstance(text, int) else 0


def _constant(bits):
    """Yosys constant bits, lowest first, as Verilog."""
    if len(set(bits)) == 1 and bits[0] in "0xz":
        return bits[0]
    if len(bits) == 1:
        return bits[0]
    text = "".join(reversed(bits))
    return f"{len(bits)}'b{text}" if set(text) & set("xz") else f"{len(bits)}'h{int(text, 2):x}"


def _span(name, lo, hi):
    return f"{name}[{lo}]" if lo == hi else f"{name}[{hi}:{lo}]"


@dataclass
class _Named:
    """What a net is called: bits lo.. of the signal `base`, or no name."""
    base: str
    lo: int
    width: int               # of the net
    whole: bool              # the net is the whole signal

    def bits(self, lo, hi):
        if lo == 0 and hi == self.width - 1 and self.whole:
            return self.base
        return _span(self.base, self.lo + lo, self.lo + hi)


class Netlist:
    def __init__(self, data, module, symbols=lambda name: [], locate=lambda file: file):
        """`symbols(name)`: slang symbols of a signal. `locate(file)`: the real path of a file."""
        self.module, self.locate = module, locate
        self.nets, self.boxes, self.ports = {}, [], []
        self._named = {}             # net key -> _Named or None
        self._places = {}            # net key -> its bits
        self._driver = {}            # bit -> net key
        self._names = defaultdict(list)          # bit -> [(signal, position)]
        self._signals = {}           # signal -> bits
        self._symbols = {}

        for name, n in data["netnames"].items():
            if not n.get("hide_name"):
                self._signals[name] = n["bits"]
                self._symbols[name] = symbols(name)
                for i, b in enumerate(n["bits"]):
                    self._names[b].append((name, i))

        cells = [(n, c, self._connections(c)) for n, c in data["cells"].items()
                 if c["type"] != "$scopeinfo"]
        outputs = {}
        for name, p in data["ports"].items():
            if p["direction"] != "output":
                self._drive(f"port {name}", p["bits"])
        for name, _, connections in cells:
            for pin, direction, bits, _ in connections:
                if direction == "output":
                    outputs[name, pin] = self._drive(f"{name}.{pin}", bits)
        for name, cell, connections in cells:
            self.boxes.append(self._box(name, cell, connections, outputs))
        for name, p in data["ports"].items():
            if p["direction"] == "output":
                self.ports += [replace(q, dir="out") for q in self._inputs(name, p["bits"])]
            else:
                self.ports.append(Pin(name, "inout" if p["direction"] == "inout" else "in",
                                      nets=self._keys(p["bits"])))

    # ---- nets
    def _keys(self, bits):
        return list(dict.fromkeys(self._driver[b] for b in bits if b in self._driver))

    def _drive(self, key, bits):
        """Make a net for the bits an output drives. Returns the net keys of the output."""
        new = [b for b in dict.fromkeys(bits) if isinstance(b, int) and b not in self._driver]
        if new:
            for b in new:
                self._driver[b] = key
            self._places[key] = {b: i for i, b in enumerate(new)}
            named = self._named[key] = self._name(new)
            touching = list(dict.fromkeys(n for b in new for n, _ in self._names.get(b, ())))
            net = self.nets[key] = Net(key, "", "" if len(new) == 1 else f"{len(new)} bits")
            if named:
                net.name = named.bits(0, len(new) - 1)
                net.symbols = list(self._symbols[named.base])
            elif touching:           # an output of several signals, such as {a, b} = x
                net.name = ", ".join(touching[:3]) + ("…" if len(touching) > 3 else "")
                net.symbols = [s for n in touching for s in self._symbols[n]]
            elif len(new) > 1:
                net.width = f"[{len(new) - 1}:0]"
            net.paths = [s.hierarchicalPath for n in touching for s in self._symbols[n]]
        return self._keys(bits)

    def _name(self, bits):
        """The smallest signal that has these bits side by side."""
        found = []
        for name, at in self._names.get(bits[0], ()):
            signal = self._signals[name]
            if signal[at:at + len(bits)] == bits:
                found.append((len(signal), name.count("."), name, at))
        if not found:
            return None
        size, _, name, at = min(found, key=lambda f: f[:2])
        return _Named(name, at, len(bits), size == len(bits))

    # ---- pins
    def _inputs(self, pin, bits, low=False):
        """One Pin for each net, and each run of constant bits, that an input takes."""
        groups = {}                  # source -> bit positions
        last = run = None
        for i, b in enumerate(bits):
            source = self._driver.get(b)
            if source is None:       # constant, or a bit that nothing drives
                kind = "constant" if isinstance(b, str) else "open"
                if last != kind:
                    run = (kind, i)
                last = kind
                groups.setdefault(run, []).append(i)
            else:
                last = None
                groups.setdefault(source, []).append(i)
        pins = []
        for source, at in groups.items():
            name = pin
            if len(groups) > 1:
                name = _span(pin, at[0], at[-1]) if at[-1] - at[0] == len(at) - 1 else pin + "[…]"
            taken = [bits[i] for i in at]
            if isinstance(source, tuple):
                text = _constant(taken) if source[0] == "constant" else self._open(taken)
                pins.append(Pin(f"{name} = {text}", "in", low=low))
            else:
                text = self._part(source, taken)
                pins.append(Pin(name + (f" = {text}" if text else ""), "in", nets=[source], low=low))
        return pins

    def _open(self, bits):
        names = list(dict.fromkeys(n for b in bits for n, _ in self._names.get(b, ())))
        return (names[0] if names else "?") + ", not driven"

    def _part(self, key, bits):
        """Which bits of a net these are, or "" for all of it in order."""
        places = [self._places[key][b] for b in bits]
        named, size = self._named[key], len(self._places[key])
        lo, hi = places[0], places[-1]
        if places == list(range(size)):
            return ""
        of = named.bits if named else lambda a, b: _span("", a, b) if size > 1 else ""
        if places == list(range(lo, lo + len(places))):
            return of(lo, hi)
        if len(set(places)) == 1:
            return f"{len(places)} × {of(lo, lo)}".rstrip(" ×") if of(lo, lo) else f"{len(places)} ×"
        return "bits of " + (named.base if named else self.nets[key].name or "it")

    # ---- cells
    def _connections(self, cell):
        """[(pin, direction, bits, active low)] of a cell."""
        params, directions = cell["parameters"], cell["port_directions"]
        if cell["type"] == "$mem_v2":
            return self._memory(cell)
        out = []
        for pin, bits in cell["connections"].items():
            low = f"{pin}_POLARITY" in params and not _number(params[f"{pin}_POLARITY"])
            out.append((pin, directions.get(pin, "input"), bits, low))
        return out

    def _memory(self, cell):
        """A memory has all its ports side by side in each connection. Take them apart."""
        params, wires = cell["parameters"], cell["connections"]
        abits, width = _number(params["ABITS"]), _number(params["WIDTH"])

        def flag(name, i):
            text = params[name]
            return text[-1 - i] == "1" if isinstance(text, str) else bool(text >> i & 1)
        out, clocks = [], {}
        for kind, word, data in (("WR", "write", "input"), ("RD", "read", "output")):
            count = _number(params[f"{kind}_PORTS"])
            for i in range(count):
                n = f" {i}" if count > 1 else ""
                out.append((f"{word} addr{n}", "input", wires[f"{kind}_ADDR"][i * abits:][:abits],
                            False))
                out.append((f"{word} data{n}", data, wires[f"{kind}_DATA"][i * width:][:width],
                            False))
                clocked = flag(f"{kind}_CLK_ENABLE", i)
                if clocked:
                    clocks.setdefault(wires[f"{kind}_CLK"][i], flag(f"{kind}_CLK_POLARITY", i))
                if kind == "WR":
                    enable = wires["WR_EN"][i * width:][:width]
                    out.append((f"write en{n}", "input",
                                enable[:1] if len(set(enable)) == 1 else enable, False))
                elif clocked and wires["RD_EN"][i] != "1":
                    out.append((f"read en{n}", "input", [wires["RD_EN"][i]], False))
        out += [("clk", "input", [b], not rising) for b, rising in clocks.items()]
        return out

    def _box(self, name, cell, connections, outputs):
        kind, params = cell["type"], cell["parameters"]
        pins = []
        for pin, direction, bits, low in connections:
            if direction == "output":
                keys = outputs[name, pin]
                pins.append(Pin(pin, "out", nets=keys, low=low))
            elif direction == "inout":
                pins.append(Pin(pin, "inout", nets=self._keys(bits)))
            else:
                pins += self._inputs(pin, bits, low)
        where = self._where(cell["attributes"].get("src", ""))
        path = f"{self.module.path}.{name}"
        if not kind.startswith("$"):             # an instance
            target = self.module.design.find(path)
            if target is None:
                return Box(name, "unresolved", name, kind, pins, where=where, paths=[path])
            return Box(name, "hier" if target.has_submodules() else "rtl", name, target.module,
                       pins, target=target, where=where, paths=[path])
        if kind == "$mem_v2":
            memory = params["MEMID"].lstrip("\\")
            size = f"memory, {_number(params['SIZE'])} × {_number(params['WIDTH'])} bits"
            return Box(name, "reg", memory, size, pins, where=where,
                       paths=[f"{self.module.path}.{memory}"])
        if _REGISTER.match(kind):
            key = next((k for p in pins if p.dir == "out" for k in p.nets), None)
            named = self._named.get(key)
            resets = [f"{word} reset to {_constant(params[p][::-1])}"
                      for p, word in (("ARST_VALUE", "asynchronous"), ("SRST_VALUE", "synchronous"))
                      if isinstance(params.get(p), str)]
            return Box(name, "reg", self.nets[key].name if key else "?",
                       "latch" if "latch" in kind else "register", pins, ", ".join(resets),
                       where=where, paths=[s.hierarchicalPath for s in self._symbols[named.base]]
                       if named else [])
        title, words = _CELLS.get(kind[1:], (kind[1:], "Yosys cell"))
        if kind == "$logic_not" and len(cell["connections"]["A"]) > 1:
            title, words = "= 0", "no bit set"
        return Box(name, "gate", title, words, pins, where=where)

    def _where(self, src):
        """(file, line) from Yosys's file:line.column-line.column|..."""
        m = re.match(r"(.*?):(\d+)\.\d+", src.split("|")[0])
        return (self.locate(m[1]), int(m[2])) if m else None

    # ---- what to draw
    def contents(self):
        if len(self.boxes) > MAX_CELLS:
            return Contents([], [], {}, f"This schematic has {len(self.boxes)} cells, too many to "
                            "read in one drawing.\n\nRight-click a signal in the source and choose "
                            "“Show the logic around” it.")
        return Contents(self.boxes, self.ports, self.nets)

    def find(self, paths):
        """(net keys, boxes) of the signals and memories at some hierarchical paths."""
        def match(path):
            return any(path == p or path.startswith((p + ".", p + "[")) for p in paths)
        return ([k for k, n in self.nets.items() if any(map(match, n.paths))],
                [b for b in self.boxes if b.kind == "reg" and any(map(match, b.paths))])

    def around(self, keys, boxes=()):
        """(Contents, complete) with the logic that computes some nets and the logic that uses them.

        It ends at registers, memories, instances and ports. A register or memory that holds the
        signal itself is passed, so that what is stored there can be seen."""
        drivers, loads = defaultdict(list), defaultdict(list)
        for b in self.boxes:
            for p in b.pins:
                for k in p.nets:
                    (loads if p.dir == "in" else drivers)[k].append(b)
                    if p.dir == "inout":
                        loads[k].append(b)

        def inputs(box):
            return [k for p in box.pins if p.dir == "in" and p.name.split(" ")[0] not in _CLOCKING
                    for k in p.nets]

        def results(box):
            return [k for p in box.pins if p.dir != "in" for k in p.nets]
        start = list(dict.fromkeys([*keys, *(k for b in boxes for k in results(b))]))
        shown = {b.id: b for b in boxes}
        reached = set(start)
        queue = deque([(k, back) for k in start for back in (True, False)])
        queue.extend((k, True) for b in boxes for k in inputs(b))
        seen, complete = set(queue), True
        while queue:                             # nearest first, so that a cut leaves the best part
            key, back = queue.popleft()
            reached.add(key)
            for b in (drivers if back else loads)[key]:
                if b.id not in shown and len(shown) >= MAX_AROUND:
                    complete = False
                    continue
                shown[b.id] = b
                holds = back and key in start and b.kind == "reg"
                if b.kind == "gate" or holds:
                    for k in inputs(b) if back else results(b):
                        if (k, back) not in seen:
                            seen.add((k, back))
                            queue.append((k, back))
        ports = [p for p in self.ports if reached & set(p.nets)]
        ends = defaultdict(int)
        for pin in [p for b in shown.values() for p in b.pins] + ports:
            for k in pin.nets:
                ends[k] += 1
        drawn = {k for k, n in ends.items() if n > 1
                 and (any(b.id in shown for b in drivers[k]) or any(k in p.nets for p in ports))}
        drawn |= set(start)
        order = [self._cut(b, drawn) for b in self.boxes if b.id in shown]
        ports = [replace(p, nets=[k for k in p.nets if k in drawn]) for p in ports]
        return Contents(order, ports, {k: n for k, n in self.nets.items() if k in drawn}), complete

    def _cut(self, box, drawn):
        """The box with only the drawn nets; the names of the others are written on its pins."""
        pins, left = [], 0
        for p in box.pins:
            nets = [k for k in p.nets if k in drawn]
            if nets == p.nets:
                pins.append(p)
            elif nets:
                pins.append(replace(p, nets=nets))
            elif box.kind in ("reg", "gate"):
                name = self.nets[p.nets[0]].name or "…"
                pins.append(replace(p, nets=[], name=p.name if " = " in p.name
                                    else f"{p.name} = {name}",
                                    text=name))
            else:
                left += 1
        if left:
            pins.append(Pin(f"+ {left} more", "in"))
        return replace(box, pins=pins)
