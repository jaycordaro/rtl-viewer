"""Reads a SystemVerilog codebase with slang and describes what is inside each module instance.

    design = load(["path/to/rtl"])       # folders, source files and .f file lists
    design.tops                          # list of Module
    view = design.tops[0].contents()     # boxes, boundary ports and nets, ready to draw

No Qt in here.
"""
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

import pyslang
from pyslang import ast, parsing, syntax

K = ast.SymbolKind
X = ast.ExpressionKind

SOURCE_EXT = {".sv", ".v"}
HEADER_EXT = {".svh", ".vh", ".h"}
SKIP_DIRS = {"node_modules", "__pycache__", "obj_dir"}
LOGIC = "\0logic"            # id of the box that stands for a module's own always/assign code

_CLOCK_RESET = re.compile(r"clk|clock|(^|_)a?rst|reset", re.I)


# ------------------------------------------------------------------ what the GUI sees

@dataclass
class Pin:
    name: str
    dir: str                 # "in", "out" or "inout"
    width: str = ""          # "[7:0]", a type name, or "" for one bit
    nets: list = field(default_factory=list)     # net keys; several for a concatenation
    text: str = ""           # the connected expression as written
    low: bool = False        # active low, or clocked by the falling edge


@dataclass
class Box:
    id: str
    kind: str                # "hier", "rtl", "unresolved", "logic"; "reg", "gate" in a schematic
    name: str                # instance name
    module: str              # module name
    pins: list
    params: str = ""
    count: int = 1           # instances drawn as this one box
    target: object = None    # Module to open or show
    where: tuple = None      # (file, line) of the instantiation
    paths: list = field(default_factory=list)    # hierarchical paths of the instances


@dataclass
class Net:
    key: str
    name: str
    width: str = ""
    symbols: list = field(default_factory=list)  # slang symbols drawn as this net, for tracing.py
    paths: list = field(default_factory=list)    # other signals that share bits with this net

    @property
    def is_clock_reset(self):
        return bool(_CLOCK_RESET.search(self.name.rsplit(".", 1)[-1]))


@dataclass
class Contents:
    boxes: list
    ports: list              # Pin per boundary port, dir as declared on the module
    nets: dict               # key -> Net
    note: str = "Nothing to draw here"           # shown if there is nothing


class Module:
    """One module instance in the elaborated design."""

    def __init__(self, design, symbol):
        self.design = design
        self.symbol = symbol
        self.path = symbol.hierarchicalPath
        self.name = self.path.rsplit(".", 1)[-1]
        self.module = symbol.definition.name

    def source(self):
        """(file, first line, last line) of the module definition."""
        return self.design.extent(self.symbol.definition)

    def files(self):
        """The module's file, after the files of the packages it needs."""
        return self.design.with_packages(self.source()[0])

    def overrides(self):
        """{name: value} of the parameters this instance sets."""
        return {p.name: str(p.value) for p in self.symbol.body
                if p.kind == K.Parameter and p.isOverridden and not p.isLocalParam}

    def has_submodules(self):
        return next(_children(self.symbol.body), None) is not None

    def contents(self, expand_arrays=False):
        return _Reader(self, expand_arrays).read()


class Design:
    def __init__(self, compilation, trees, source_manager, files, missing, defines, incdirs):
        self._keep = (compilation, trees)        # slang objects refer into these
        self._sm = source_manager
        self.files = files
        self.defines, self.incdirs = defines, incdirs
        self.missing = missing                   # paths named in a .f list that do not exist
        self._compilation = compilation
        self.tops = [Module(self, s) for s in compilation.getRoot().topInstances]

    def locate(self, loc):
        sm = self._sm
        loc = sm.getFullyExpandedLoc(loc)
        return str(sm.getFullPath(loc.buffer)), sm.getLineNumber(loc)

    def position(self, loc):
        """(file, line, column) where the text itself is, also for a macro argument."""
        sm = self._sm
        loc = sm.getFullyOriginalLoc(loc)
        return str(sm.getFullPath(loc.buffer)), sm.getLineNumber(loc), sm.getColumnNumber(loc)

    @property
    def single_unit(self):
        """Whether all files were read as one compilation unit."""
        return len(self._keep[1]) == 1 and len(self.files) > 1

    def definitions(self):
        """All module and interface definitions."""
        return [d for d in self._compilation.getDefinitions() if d.kind == K.Definition]

    def extent(self, definition):
        """(file, first line, last line) of a definition."""
        file, line = self.locate(definition.location)
        last = line
        if definition.syntax is not None:
            first = self.locate(definition.syntax.sourceRange.start)
            end = self.locate(definition.syntax.sourceRange.end)
            if first[0] == file:
                line = first[1]
            if end[0] == file:
                last = end[1]
        return file, line, max(line, last)

    def with_packages(self, file):
        """`file` preceded by the files of all packages it uses, directly or not."""
        homes = {p.name: self.locate(p.location)[0] for p in self._compilation.getPackages()
                 if p.name != "std"}
        order, seen = [], set()

        def add(f):
            if f in seen:
                return
            seen.add(f)
            for name in re.findall(r"\b(\w+)\s*::", Path(f).read_text(errors="replace")):
                if name in homes:
                    add(homes[name])
            order.append(f)
        add(file)
        return order

    def find(self, path):
        """The Module at a hierarchical path, or None."""
        for top in self.tops:
            if path == top.path:
                return top
            if path.startswith(top.path + "."):
                found = self._descend(top.symbol.body, path)
                return Module(self, found) if found is not None else None
        return None

    def _descend(self, scope, path):
        for s in _children(scope):
            if s.kind != K.Instance:
                continue
            p = s.hierarchicalPath
            if p == path:
                return s
            if path.startswith(p + "."):
                return self._descend(s.body, path)
        return None

    def problems(self):
        """(number of errors, report text) from slang, plus missing files."""
        diags = [d for d in self._compilation.getAllDiagnostics() if d.isError()]
        text = "".join(f"file list names a missing file: {m}\n" for m in self.missing)
        if diags:
            text += pyslang.DiagnosticEngine.reportAll(self._sm, diags[:500])
        return len(diags) + len(self.missing), text


def tops_contents(design):
    """The top modules as unconnected boxes."""
    boxes = []
    for m in design.tops:
        pins = [Pin(p.name, p.dir, p.width) for p in m.contents().ports]
        boxes.append(Box(m.path, "hier" if m.has_submodules() else "rtl", m.name, m.module, pins,
                         target=m, where=None, paths=[m.path]))
    return Contents(boxes, [], {})


# ------------------------------------------------------------------ loading

class LoadError(Exception):
    pass


def _read_file_list(path, out, seen):
    """Read a .f list. Relative paths are tried next to the list, then in the current folder."""
    path = Path(path).resolve()
    if path in seen:
        return
    seen.add(path)
    text = path.read_text(errors="replace")
    text = re.sub(r"/\*.*?\*/", " ", text, flags=re.S)
    text = re.sub(r"(^|\s)(//|#).*", " ", text)

    def resolve(name):
        name = Path(os.path.expandvars(name.strip('"'))).expanduser()
        beside = path.parent / name
        return beside if beside.exists() or not name.exists() else name.resolve()

    words = iter(re.findall(r'"[^"]*"|\S+', text))
    for w in words:
        if w.startswith("+incdir+"):
            out["incdirs"] += [str(resolve(d)) for d in w[8:].split("+") if d]
        elif w.startswith("+define+"):
            out["defines"] += [d for d in w[8:].split("+") if d]
        elif w in ("-f", "-F", "-v", "-y", "-I", "-D"):
            arg = next(words, None)
            if arg is None:
                break
            if w == "-D":
                out["defines"].append(arg)
            elif w == "-I":
                out["incdirs"].append(str(resolve(arg)))
            elif not resolve(arg).exists():
                out["missing"].append(str(resolve(arg)))
            elif w in ("-f", "-F"):
                _read_file_list(resolve(arg), out, seen)
            else:
                _add_path(resolve(arg), out, seen)
        elif w.startswith("-I"):
            out["incdirs"].append(str(resolve(w[2:])))
        elif w.startswith("-D"):
            out["defines"].append(w[2:])
        elif w[0] in "+-":
            continue                             # simulator switches we do not need
        elif resolve(w).exists():
            _add_path(resolve(w), out, seen)
        else:
            out["missing"].append(str(resolve(w)))


def _add_path(path, out, seen):
    path = Path(path).expanduser()
    if path.is_dir():
        for folder, dirs, names in os.walk(path):
            dirs[:] = sorted(d for d in dirs if d[0] != "." and d not in SKIP_DIRS)
            exts = {Path(n).suffix.lower() for n in names}
            if exts & (SOURCE_EXT | HEADER_EXT):
                out["incdirs"].append(folder)
            out["files"] += [os.path.join(folder, n) for n in sorted(names)
                             if n[0] != "." and Path(n).suffix.lower() in SOURCE_EXT]
    elif path.suffix.lower() == ".f":
        _read_file_list(path, out, seen)
    elif path.is_file():
        out["files"].append(str(path))
        out["incdirs"].append(str(path.parent))
    else:
        raise LoadError(f"No such file or folder: {path}")


def load(paths, defines=(), incdirs=()):
    out = {"files": [], "incdirs": list(incdirs), "defines": list(defines), "missing": []}
    for p in paths:
        _add_path(p, out, set())
    files = list(dict.fromkeys(os.path.realpath(f) for f in out["files"]))
    if not files:
        raise LoadError("No .sv or .v files found in: " + ", ".join(map(str, paths)))

    pp = parsing.PreprocessorOptions()
    pp.additionalIncludePaths = list(dict.fromkeys(out["incdirs"]))
    pp.predefines = [d if "=" in d else d + "=1" for d in out["defines"]]
    bag = pyslang.Bag([pp])

    def parse(single_unit):
        sm = pyslang.SourceManager()
        if single_unit:
            return sm, [syntax.SyntaxTree.fromFiles(files, sm, bag)]
        return sm, [syntax.SyntaxTree.fromFile(f, sm, bag) for f in files]

    def unknown_macros(trees):
        return sum(d.code == pyslang.Diags.UnknownDirective for t in trees for d in t.diagnostics)

    # Normally each file stands alone. Some codebases rely on `define carrying over from an
    # earlier file; if macros are missing, try compiling everything as one unit instead.
    sm, trees = parse(False)
    missing_macros = unknown_macros(trees)
    if missing_macros and len(files) > 1:
        sm1, one = parse(True)
        if unknown_macros(one) < missing_macros:
            sm, trees = sm1, one

    compilation = ast.Compilation()
    for t in trees:
        compilation.addSyntaxTree(t)
    design = Design(compilation, trees, sm, files, out["missing"], out["defines"],
                    pp.additionalIncludePaths)
    if not design.tops:
        raise LoadError(f"Read {len(files)} files but found no top-level module.\n\n"
                        + design.problems()[1][:3000])
    return design


# ------------------------------------------------------------------ walking a module body

def _members(scope):
    """Symbols in a module body, looking through generate blocks."""
    for s in scope:
        if s.kind == K.GenerateBlock:
            if not s.isUninstantiated:
                yield from _members(s)
        elif s.kind == K.GenerateBlockArray:
            yield from _members(s)
        else:
            yield s


def _flatten(array):
    for s in array:
        if s.kind == K.InstanceArray:
            yield from _flatten(s)
        else:
            yield s


def _is_interface(s):
    if s.kind == K.InstanceArray:
        first = next(_flatten(s), None)
        return first is not None and _is_interface(first)
    return s.kind == K.Instance and s.isInterface


def _children(scope):
    """Submodule instances, including ones whose module was not found. Interfaces are nets."""
    for s in _members(scope):
        if s.kind == K.UninstantiatedDef and not s.isChecker:
            yield s
        elif s.kind == K.Instance and s.isModule:
            yield s
        elif s.kind == K.InstanceArray and not _is_interface(s):
            yield from (i for i in _flatten(s) if i.kind == K.Instance and i.isModule)


def _width(type_):
    if type_ is None:
        return ""
    if type_.isIntegral:
        return f"[{type_.bitWidth - 1}:0]" if type_.bitWidth > 1 else ""
    return re.sub(r"\$(?=\[)", " ", str(type_))     # slang writes unpacked ranges as $[0:3]


def _strip(path):
    """Drop the last piece of a hierarchical path: a.b[3] -> a.b -> a -> ''."""
    if path.endswith("]"):
        return path[:path.rfind("[")]
    return path.rpartition(".")[0]


def _modport_dir(modport):
    """An interface connection is drawn as an output if its modport mostly drives."""
    if modport is None:
        return "inout"
    dirs = [getattr(p, "direction", None) for p in modport]
    outs = dirs.count(ast.ArgumentDirection.Out)
    ins = dirs.count(ast.ArgumentDirection.In)
    return "out" if outs > ins else "in" if ins else "inout"


_DIR = {ast.ArgumentDirection.In: "in", ast.ArgumentDirection.Out: "out"}


class _Reader:
    def __init__(self, module, expand_arrays):
        self.module = module
        self.expand = expand_arrays
        self.body = module.symbol.body
        self.prefix = module.path + "."
        self.nets = {}
        self.known = {}              # hierarchical path -> net key
        self.declared = {}           # hierarchical path -> where the signal is declared
        self.interfaces = set()      # paths in `known` that are interfaces, not plain signals
        self.reads, self.writes = set(), set()
        self.has_logic = False

    # ---- names
    def _relative(self, path):
        return path[len(self.prefix):] if path.startswith(self.prefix) else path

    def _key(self, path):
        rel = self._relative(path)
        return rel if self.expand else re.sub(r"\[-?\d+\]", "[*]", rel)

    def _add_net(self, path, width, symbol):
        key = self._key(path)
        self.known[path] = key
        net = self.nets.setdefault(key, Net(key, key, width))
        if symbol is not None:
            net.symbols.append(symbol)
        return key

    def _resolve(self, symbol):
        """Net key for a referenced symbol, or None if it is not a signal of this module."""
        path = symbol.hierarchicalPath
        if path in self.known:
            # A variable local to an unnamed block has the same path as a module-level one.
            declared = self.declared.get(path)
            local = declared is not None and symbol.location != declared
            return None if local else self.known[path]
        while path:                              # bus.valid -> bus, arr[2] -> arr
            path = _strip(path)
            if path in self.known:
                return self.known[path] if path in self.interfaces else None
        return None

    # ---- expressions
    def _scan(self, node, reads, writes):
        """Collect the nets an expression, statement or block reads and writes."""
        def visit(n):
            if not isinstance(n, ast.Expression):
                return ast.VisitAction.Advance
            if n.kind == X.Assignment:
                self._targets(n.left, reads, writes)
                n.right.visit(visit)
                return ast.VisitAction.Skip
            if n.kind == X.UnaryOp and n.op in _INCDEC:
                self._targets(n.operand, reads, writes)
                return ast.VisitAction.Skip
            if n.kind in (X.NamedValue, X.HierarchicalValue):
                reads.append(self._resolve(n.symbol))
            elif n.kind == X.ArbitrarySymbol:
                reads.append(self._resolve(n.symbol))
            return ast.VisitAction.Advance
        node.visit(visit)

    def _targets(self, e, reads, writes):
        """Nets written when e is the left side of an assignment."""
        if e.kind in (X.NamedValue, X.HierarchicalValue):
            writes.append(self._resolve(e.symbol))
        elif e.kind == X.ElementSelect:
            self._targets(e.value, reads, writes)
            self._scan(e.selector, reads, reads)
        elif e.kind == X.RangeSelect:
            self._targets(e.value, reads, writes)
            self._scan(e.left, reads, reads)
            self._scan(e.right, reads, reads)
        elif e.kind == X.MemberAccess:
            self._targets(e.value, reads, writes)
        elif e.kind == X.Concatenation:
            for o in e.operands:
                self._targets(o, reads, writes)
        elif e.kind == X.Conversion:
            self._targets(e.operand, reads, writes)
        else:
            self._scan(e, writes, writes)

    def _connected(self, expr):
        found = []
        if expr is not None:
            self._scan(expr, found, found)
        return [k for k in dict.fromkeys(found) if k]

    # ---- the module
    def read(self):
        ports = self._declare()
        boxes = self._boxes()
        if boxes:
            self._logic()
            shared = {k for b in boxes for p in b.pins for k in p.nets}
            shared |= {k for p in ports for k in p.nets}
            pins = [Pin(self.nets[k].name, "in", self.nets[k].width, [k])
                    for k in self.nets if k in self.reads & shared and k not in self.writes]
            pins += [Pin(self.nets[k].name, "out", self.nets[k].width, [k])
                     for k in self.nets if k in self.writes & shared]
            if self.has_logic and pins:
                boxes.append(Box(LOGIC, "logic", "RTL in this module", self.module.module, pins,
                                 target=self.module))
        return Contents(boxes, ports, self.nets)

    def _declare(self):
        for s in _members(self.body):
            if s.kind in (K.Net, K.Variable):
                self._add_net(s.hierarchicalPath, _width(s.type), s)
                self.declared[s.hierarchicalPath] = s.location
            elif _is_interface(s):
                first = next(_flatten(s)) if s.kind == K.InstanceArray else s
                self._add_net(s.hierarchicalPath, first.definition.name, s)
                self.interfaces.add(s.hierarchicalPath)
        ports = []
        for p in self.body.portList:
            if p.kind == K.InterfacePort:
                actual, modport = p.connection or (None, None)
                width = p.interfaceDef.name if p.interfaceDef else "interface"
                key = self._add_net(p.hierarchicalPath, width, actual)
                self.interfaces.add(p.hierarchicalPath)
                if actual is not None:
                    # Names used inside this module resolve to the interface instance outside it.
                    self.known[actual.hierarchicalPath] = key
                    self.interfaces.add(actual.hierarchicalPath)
                ports.append(Pin(p.name, _modport_dir(modport), width, [key]))
            elif p.kind == K.Port:
                inner = p.internalSymbol
                key = self._resolve(inner) if inner is not None else None
                ports.append(Pin(p.name, _DIR.get(p.direction, "inout"), _width(p.type),
                                 [key] if key else []))
        return ports

    def _boxes(self):
        groups = {}
        for s in _children(self.body):
            if s.kind == K.UninstantiatedDef:
                box = self._unresolved(s)
            else:
                box = self._instance(s)
            path = self._relative(s.hierarchicalPath)
            sig = (self._key(s.hierarchicalPath) if not self.expand else path, box.module,
                   box.params, tuple((p.name, p.width, tuple(p.nets)) for p in box.pins))
            groups.setdefault(sig, []).append((path, box))
        boxes = []
        for members in groups.values():
            path, box = members[0]
            box.count = len(members)
            box.paths = [self.prefix + p for p, _ in members]
            box.name = _range_name([p for p, _ in members])
            boxes.append(box)
        self._guess_directions(boxes)
        return boxes

    def _instance(self, s):
        module = Module(self.module.design, s)
        pins = []
        for c in s.portConnections:
            port = c.port
            if port.kind == K.InterfacePort:
                actual, modport = c.ifaceConn
                key = self._resolve_interface(actual)
                pins.append(Pin(port.name, _modport_dir(modport),
                                port.interfaceDef.name if port.interfaceDef else "interface",
                                [key] if key else [], self.nets[key].name if key else ""))
            else:
                expr = c.expression
                shown = expr
                if expr is not None and expr.kind == X.Assignment:
                    shown = expr.left            # how slang represents an output connection
                text = str(shown.syntax).strip() if shown is not None and shown.syntax else ""
                pins.append(Pin(port.name, _DIR.get(getattr(port, "direction", None), "inout"),
                                _width(port.type), self._connected(shown), text))
        params = ", ".join(f"{p.name}={p.value}" for p in s.body
                           if p.kind == K.Parameter and p.isPortParam)
        kind = "hier" if module.has_submodules() else "rtl"
        return Box(s.hierarchicalPath, kind, "", module.module, pins, params, target=module,
                   where=self.module.design.locate(s.location))

    def _resolve_interface(self, symbol):
        path = symbol.hierarchicalPath if symbol is not None else ""
        while path and path not in self.known:
            path = _strip(path)
        return self.known.get(path)

    def _unresolved(self, s):
        pins = []
        names = list(s.portNames)
        for i, c in enumerate(s.portConnections):
            expr = getattr(c, "expr", None)
            text = str(expr.syntax).strip() if expr is not None and expr.syntax else ""
            name = names[i] if i < len(names) and names[i] else f"port {i + 1}"
            pins.append(Pin(name, "?", "", self._connected(expr), text))
        return Box(s.hierarchicalPath, "unresolved", "", s.definitionName, pins,
                   where=self.module.design.locate(s.location))

    def _guess_directions(self, boxes):
        """Ports of a module we have no source for: an undriven net must be driven by it."""
        if not any(b.kind == "unresolved" for b in boxes):
            return
        self._logic()
        driven = set(self.writes)
        driven |= {k for b in boxes for p in b.pins if p.dir in ("out", "inout") for k in p.nets}
        for p in self.body.portList:
            if p.kind == K.Port and p.direction != ast.ArgumentDirection.Out \
                    and p.internalSymbol is not None:
                driven.add(self._resolve(p.internalSymbol))
        for b in boxes:
            for p in b.pins:
                if p.dir == "?":
                    drives = p.nets and not any(k in driven for k in p.nets)
                    p.dir = "out" if drives else "in"
                    if drives:
                        driven.update(p.nets)

    def _logic(self):
        if self.has_logic:
            return
        reads, writes = [], []
        for s in _members(self.body):
            if s.kind in (K.ContinuousAssign, K.ProceduralBlock, K.PrimitiveInstance):
                self.has_logic = True
                if s.kind == K.PrimitiveInstance:
                    for c in s.portConnections:
                        self._scan(c, reads, writes)
                else:
                    self._scan(s, reads, writes)
            elif s.kind == K.Subroutine:
                self._scan(s.body, reads, writes)
            elif s.kind in (K.Net, K.Variable) and s.initializer is not None:
                self.has_logic = True
                self._scan(s.initializer, reads, writes)
                writes.append(self._resolve(s))
        self.reads = {k for k in reads if k}
        self.writes = {k for k in writes if k}


_INCDEC = {ast.UnaryOperator.Preincrement, ast.UnaryOperator.Predecrement,
           ast.UnaryOperator.Postincrement, ast.UnaryOperator.Postdecrement}


def _range_name(paths):
    """eng[0].u, eng[1].u, eng[2].u -> eng[0:2].u"""
    if len(paths) == 1:
        return paths[0]
    numbers = [[int(n) for n in re.findall(r"\[(-?\d+)\]", p)] for p in paths]
    columns = iter(list(zip(*numbers)))

    def span(_):
        c = next(columns)
        return f"[{min(c)}]" if min(c) == max(c) else f"[{min(c)}:{max(c)}]"
    return re.sub(r"\[-?\d+\]", span, paths[0])
