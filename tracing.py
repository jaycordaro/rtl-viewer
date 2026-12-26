"""Finds what drives a signal and what reads it, following ports up and down the hierarchy.

    result = Tracer(design).trace([symbol], DRIVERS)     # or LOADS
    result.hits                                          # list of Hit

A trace stops at the code that assigns or reads the signal; it does not go on through that code to
other signals. Constant selects are followed bit by bit. A select that is not constant counts as the
whole signal, so a result can hold too much but not too little.

Modules are read when a trace first reaches them. No Qt in here.
"""
import math
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

from pyslang import ast

from model import _INCDEC, K, X, Module, _flatten, _members

DRIVERS, LOADS = "drivers", "loads"
LIMIT = 2000                 # hits; a clock can have any number of loads
WHOLE = (0, math.inf)

_IN, _OUT = ast.ArgumentDirection.In, ast.ArgumentDirection.Out
_SELECTS = (X.NamedValue, X.HierarchicalValue, X.ElementSelect, X.RangeSelect, X.MemberAccess)


@dataclass
class Hit:
    """One place that drives or reads the signal."""
    module: Module           # the module (or interface) that holds the code
    kind: str                # "assign", "always_ff", "top-level input", ...
    signal: str              # full path of the signal, as it is known there
    where: tuple             # (file, line)
    text: str                # that source line
    box: str = None          # path of the instance, if the place is a port connection


@dataclass
class Result:
    hits: list = field(default_factory=list)
    truncated: bool = False


@dataclass
class _Use:
    key: tuple
    bits: tuple
    write: bool
    kind: str
    signal: str
    loc: object
    box: str = None


@dataclass
class _Piece:
    """Bits lo..hi of a port, and the signal bits or the expression connected to them."""
    lo: float
    hi: float
    symbol: object = None    # None: an expression
    bits: tuple = WHOLE
    exact: bool = True       # the bits correspond one to one
    loc: object = None

    def inward(self, bits):
        """Port bits for these signal bits, or None if they do not meet."""
        return self._map(bits, self.bits, (self.lo, self.hi))

    def outward(self, bits):
        """Signal bits for these port bits, or None if they do not meet."""
        return self._map(bits, (self.lo, self.hi), self.bits)

    def _map(self, bits, source, target):
        both = _overlap(bits, source)
        if both is None or not self.exact:
            return both and target
        shift = target[0] - source[0]
        return both[0] + shift, both[1] + shift


@dataclass
class _Connection:
    child: object            # Module, or None if its source was not found
    path: str                # of the child instance
    name: str                # port name
    dir: object              # ArgumentDirection, or None if not known
    inner: object            # symbol of the port inside the child
    pieces: list
    loc: object


def _overlap(a, b):
    lo, hi = max(a[0], b[0]), min(a[1], b[1])
    return (lo, hi) if lo <= hi else None


def _real(symbol):
    """The signal behind a modport port."""
    while symbol.kind == K.ModportPort and symbol.internalSymbol is not None:
        symbol = symbol.internalSymbol
    return symbol


def _key(symbol):
    # A variable local to an unnamed block has the same path as a module-level one.
    return symbol.hierarchicalPath, symbol.location.offset


def _size(type_):
    """Number of bits, or infinity if that is not fixed."""
    return type_.bitstreamWidth or math.inf


def _owner(symbol):
    """The instance whose body declares the symbol, or None."""
    body = symbol.parentScope.containingInstance if symbol.parentScope is not None else None
    return body.parentInstance if body is not None else None


def port_symbol(module, name):
    """The signal behind a port, seen from inside the module; None for an interface port."""
    for p in module.symbol.body.portList:
        if p.name == name and p.kind == K.Port:
            return p.internalSymbol
    return None


# ------------------------------------------------------------------ one module

class _Body:
    """Everything one module body does with signals."""

    def __init__(self, module):
        self.module = module
        self.context = ast.EvalContext(module.symbol)
        self.uses = {}               # key -> [_Use]
        self.by_signal = {}          # key -> [(_Connection, _Piece)]
        self.by_child = {}           # instance path -> [_Connection]
        self.interfaces = []         # (child Module, path of the interface given to it)
        self._outside = {}           # path of an interface port -> the interface outside
        self.ports = {}              # key -> port symbol
        for p in module.symbol.body.portList:
            if p.kind == K.InterfacePort:
                actual = (p.connection or (None, None))[0]
                if actual is not None:
                    self._outside[p.hierarchicalPath] = actual.hierarchicalPath
            elif p.kind == K.Port and p.internalSymbol is not None:
                self.ports[_key(p.internalSymbol)] = p
        for s in _members(module.symbol.body):
            self._member(s)

    def _member(self, s):
        if s.kind == K.ContinuousAssign:
            self._scan(s, "assign")
        elif s.kind == K.ProceduralBlock:
            self._scan(s, _PROCEDURES.get(s.procedureKind, "always"))
        elif s.kind == K.PrimitiveInstance:
            for c in s.portConnections:
                self._scan(c, "gate")
        elif s.kind == K.Subroutine:
            self._scan(s.body, "function or task")
        elif s.kind in (K.Net, K.Variable) and s.initializer is not None:
            kind = "assign" if s.kind == K.Net else "initial value"
            self._scan(s.initializer, kind)
            self._add(s, WHOLE, True, kind, s.location)
        elif s.kind == K.Instance:
            self._instance(s)
        elif s.kind == K.InstanceArray:
            for i in _flatten(s):
                if i.kind == K.Instance:
                    self._instance(i)
        elif s.kind == K.UninstantiatedDef and not s.isChecker:
            self._unresolved(s)

    # ---- expressions
    def _constant(self, e):
        value = e.eval(self.context)
        try:
            return int(value.value) if value else None
        except (TypeError, ValueError):
            return None                          # has x or z bits

    def _select(self, e):
        """(symbol, bits, exact) for a signal or a part of one; None for any other expression."""
        if e.kind in (X.NamedValue, X.HierarchicalValue):
            return _real(e.symbol), (0, _size(e.symbol.type) - 1), True
        if e.kind not in _SELECTS:
            return None
        base = self._select(e.value)
        if base is None:
            return None
        symbol, (lo, hi), exact = base
        part = self._part(e) if exact else None
        if part is None or lo + part[1] > hi:
            return symbol, (lo, hi), False
        return symbol, (lo + part[0], lo + part[1]), True

    def _part(self, e):
        """Bits that a select takes from its operand, or None if that is not constant."""
        of = e.value.type.canonicalType
        if e.kind == X.MemberAccess:
            if not of.isIntegral or e.member.kind != K.Field:
                return None
            return e.member.bitOffset, e.member.bitOffset + _size(e.type) - 1
        if not of.hasFixedRange:
            return None
        if e.kind == X.ElementSelect:
            first = last = self._constant(e.selector)
            size = _size(e.type)
        else:
            first, last = self._constant(e.left), self._constant(e.right)
            if first is None or last is None:
                return None
            if e.selectionKind == ast.RangeSelectionKind.IndexedUp:
                last = first + last - 1
            elif e.selectionKind == ast.RangeSelectionKind.IndexedDown:
                last = first - last + 1
            size = _size(e.type) / (abs(first - last) + 1)
        if first is None or size == math.inf:
            return None
        left, right = of.fixedRange.left, of.fixedRange.right
        if not all(min(left, right) <= i <= max(left, right) for i in (first, last)):
            return None
        a, b = sorted(abs(i - right) for i in (first, last))
        return int(a * size), int((b + 1) * size) - 1

    def _add(self, symbol, bits, write, kind, loc, box=None):
        key = _key(symbol)
        self.uses.setdefault(key, []).append(
            _Use(key, bits, write, kind, symbol.hierarchicalPath, loc, box))

    def _scan(self, node, kind, box=None):
        """Record every signal that an expression, statement or block reads or writes."""
        def record(e, write):
            symbol, bits, _ = self._select(e)
            self._add(symbol, bits, write, kind, e.sourceRange.start, box)
            while e.kind not in (X.NamedValue, X.HierarchicalValue):
                if e.kind == X.ElementSelect:
                    e.selector.visit(visit)
                elif e.kind == X.RangeSelect:
                    e.left.visit(visit)
                    e.right.visit(visit)
                e = e.value

        def target(e):
            if e.kind == X.Concatenation:
                for o in e.operands:
                    target(o)
            elif e.kind == X.Conversion:
                target(e.operand)
            elif self._select(e):
                record(e, True)
            else:
                e.visit(visit)

        def visit(n):
            if not isinstance(n, ast.Expression):
                return ast.VisitAction.Advance
            if n.kind == X.Assignment:
                target(n.left)
                if n.isCompound:                 # a += b reads a as well
                    n.left.visit(visit)
                n.right.visit(visit)
                return ast.VisitAction.Skip
            if n.kind == X.UnaryOp and n.op in _INCDEC:
                target(n.operand)
                return ast.VisitAction.Advance
            if n.kind in _SELECTS and self._select(n):
                record(n, False)
                return ast.VisitAction.Skip
            return ast.VisitAction.Advance
        node.visit(visit)

    # ---- instances
    def _pieces(self, e):
        """Split a connected expression into pieces, lowest bit first."""
        width = _size(e.type)
        if e.kind == X.Concatenation and e.type.isIntegral:
            pieces, at = [], 0
            for o in reversed(e.operands):
                for p in self._pieces(o):
                    p.lo, p.hi = p.lo + at, p.hi + at
                    pieces.append(p)
                at += _size(o.type)
            return pieces
        if e.kind == X.Conversion and e.type.isIntegral and e.operand.type.isIntegral:
            pieces = []
            for p in self._pieces(e.operand):
                if p.lo < width:
                    if p.hi >= width:
                        if p.exact:
                            p.bits = p.bits[0], p.bits[1] - (p.hi - width + 1)
                        p.hi = width - 1
                    pieces.append(p)
            used = _size(e.operand.type)
            if used < width:                     # zero or sign extension
                pieces.append(_Piece(used, width - 1, loc=e.sourceRange.start))
            return pieces
        found = self._select(e)
        if found:
            return [_Piece(0, width - 1, *found, e.sourceRange.start)]
        return [_Piece(0, width - 1, loc=e.sourceRange.start)]

    def _connect(self, connection, expr):
        """File the connection under the signals in it."""
        self.by_child.setdefault(connection.path, []).append(connection)
        if expr is None:
            return
        for p in connection.pieces:
            if p.symbol is not None:
                self.by_signal.setdefault(_key(p.symbol), []).append((connection, p))
        self._scan_glue(expr, connection.path)

    def _scan_glue(self, e, box):
        """Reads by code inside a port connection: the ~a in .x(~a), the i in .x(a[i])."""
        if e.kind == X.Concatenation:
            for o in e.operands:
                self._scan_glue(o, box)
        elif e.kind == X.Conversion:
            self._scan_glue(e.operand, box)
        elif self._select(e):
            while e.kind not in (X.NamedValue, X.HierarchicalValue):
                if e.kind == X.ElementSelect:
                    self._scan(e.selector, "port connection", box)
                elif e.kind == X.RangeSelect:
                    self._scan(e.left, "port connection", box)
                    self._scan(e.right, "port connection", box)
                e = e.value
        else:
            self._scan(e, "port connection", box)

    def _instance(self, s):
        child, path = Module(self.module.design, s), s.hierarchicalPath
        for c in s.portConnections:
            port = c.port
            if port.kind == K.InterfacePort:
                actual = c.ifaceConn[0]
                if actual is not None:
                    p = actual.hierarchicalPath
                    self.interfaces.append((child, self._outside.get(p, p)))
            elif port.kind == K.Port:
                e = c.expression
                if e is not None and e.kind == X.Assignment:
                    e = e.left                   # how slang represents an output connection
                self._connect(_Connection(
                    child, path, port.name, port.direction, port.internalSymbol,
                    self._pieces(e) if e is not None else [],
                    e.sourceRange.start if e is not None else s.location), e)

    def _unresolved(self, s):
        names = list(s.portNames)
        for i, c in enumerate(s.portConnections):
            e = getattr(c, "expr", None)
            if e is not None:
                name = names[i] if i < len(names) and names[i] else f"port {i + 1}"
                self._connect(_Connection(None, s.hierarchicalPath, name, None, None,
                                          self._pieces(e), e.sourceRange.start), e)


_P = ast.ProceduralBlockKind
_PROCEDURES = {_P.Initial: "initial", _P.Final: "final", _P.Always: "always",
               _P.AlwaysComb: "always_comb", _P.AlwaysLatch: "always_latch",
               _P.AlwaysFF: "always_ff"}


# ------------------------------------------------------------------ across the hierarchy

class Tracer:
    """Traces in one design. Keeps what it has read, so later traces are quick."""

    def __init__(self, design):
        self.design = design
        self._bodies, self._lines = {}, {}

    def _body(self, module):
        if module.path not in self._bodies:
            self._bodies[module.path] = _Body(module)
        return self._bodies[module.path]

    def _line(self, where):
        file, number = where
        if file not in self._lines:
            try:
                self._lines[file] = Path(file).read_text("utf-8", "replace").splitlines()
            except OSError:
                self._lines[file] = []
        lines = self._lines[file]
        return lines[number - 1].strip() if 0 < number <= len(lines) else ""

    def _users(self, interface):
        """Bodies that can use the signals of an interface instance."""
        found, queue = {}, deque()
        owner = _owner(interface.symbol)
        if owner is not None:
            queue.append(Module(self.design, owner))
        while queue:
            module = queue.popleft()
            if module.path in found:
                continue
            found[module.path] = body = self._body(module)
            for child, given in body.interfaces:
                if interface.path == given or interface.path.startswith(given + "["):
                    queue.append(child)
        return list(found.values())

    def trace(self, symbols, direction):
        """`symbols`: signals, interface instances or arrays of them."""
        drivers = direction == DRIVERS
        result, known, seen = Result(), set(), set()
        queue = deque((s, WHOLE) for s in _signals(symbols))

        def hit(module, kind, signal, loc, box=None):
            where = self.design.locate(loc)
            same = module.path, kind, signal, where, box
            if same not in known:
                known.add(same)
                result.hits.append(Hit(module, kind, signal, where, self._line(where), box))

        while queue:
            if len(result.hits) >= LIMIT:
                result.truncated = True
                break
            symbol, bits = queue.popleft()
            key = _key(symbol)
            if (key, bits) in seen:
                continue
            seen.add((key, bits))
            owner = _owner(symbol)
            if owner is None:
                continue
            home = Module(self.design, owner)
            bodies = [self._body(home)]
            if owner.isInterface:
                bodies += self._users(home)

            for body in bodies:
                for u in body.uses.get(key, ()):
                    if u.write == drivers and _overlap(u.bits, bits):
                        hit(body.module, u.kind, u.signal, u.loc, u.box)
                for c, piece in body.by_signal.get(key, ()):
                    inner = piece.inward(bits)
                    if inner is None or c.dir == (_IN if drivers else _OUT):
                        continue
                    if c.inner is not None:
                        queue.append((c.inner, inner))
                    else:
                        kind = "no source, direction unknown" if c.dir is None else "port"
                        hit(body.module, kind, f"{c.path}.{c.name}", c.loc, c.path)

            port = bodies[0].ports.get(key)
            if port is None or port.direction == (_OUT if drivers else _IN):
                continue
            above = _owner(owner)
            if above is None:
                word = {_IN: "input", _OUT: "output"}.get(port.direction, "inout")
                hit(home, f"top-level {word}", symbol.hierarchicalPath, port.location)
                continue
            above = Module(self.design, above)
            for c in self._body(above).by_child.get(home.path, ()):
                if c.name != port.name:
                    continue
                if drivers and not c.pieces:
                    hit(above, "not connected", f"{c.path}.{c.name}", c.loc, c.path)
                for piece in c.pieces:
                    outer = piece.outward(bits)
                    if outer is None:
                        continue
                    if piece.symbol is not None:
                        queue.append((piece.symbol, outer))
                    elif drivers:
                        hit(above, "port connection", f"{c.path}.{c.name}", piece.loc, c.path)
        return result


def _signals(symbols):
    """Replace interfaces by the signals in them."""
    for s in symbols:
        if s.kind == K.InstanceArray:
            yield from _signals(_flatten(s))
        elif s.kind == K.Instance:
            yield from (m for m in _members(s.body) if m.kind in (K.Net, K.Variable))
        else:
            yield _real(s)
