"""Finds which signal, constant or instance an identifier in the source stands for.

    index = SourceIndex(design)
    module = index.module_at(file, line, near)          # the instance whose code is there
    name = index.name_at(module, file, line, column, word)

No Qt in here.
"""
from collections import deque
from dataclasses import dataclass, field

from pyslang import ast

from model import K, X, Module, _flatten, _members
from tracing import _owner, _real

_SIGNALS = (K.Net, K.Variable, K.FormalArgument)
_CONSTANTS = (K.Parameter, K.EnumValue)


@dataclass
class Name:
    """What an identifier stands for."""
    text: str
    module: Module                                   # where it was looked up
    symbols: list = field(default_factory=list)      # signals or interfaces; several in a generate loop
    declared: object = None                          # symbol whose declaration to show
    box: str = None                                  # path of an instance, for its name or a port of it


class SourceIndex:
    def __init__(self, design):
        self.design = design
        self._names = {}             # module path -> {(file, line, column): [(text, Name)]}
        self._extents = None

    # ---- which module
    def module_at(self, file, line, near=None):
        """The instance whose definition covers the line, as close to `near` as possible."""
        if self._extents is None:
            self._extents = [(d.name, self.design.extent(d))
                             for d in self.design.definitions()]
        inside = [(last - first, name) for name, (f, first, last) in self._extents
                  if f == file and first <= line <= last]
        if not inside:
            return None
        wanted = min(inside)[1]
        while near is not None:
            found = self._below([near.symbol], wanted)
            if found is not None:
                return found
            above = _owner(near.symbol)
            near = Module(self.design, above) if above is not None else None
        return self._below([t.symbol for t in self.design.tops], wanted)

    def _below(self, symbols, definition):
        queue = deque(symbols)
        while queue:
            s = queue.popleft()
            if s.definition.name == definition:
                return Module(self.design, s)
            for m in _members(s.body):
                if m.kind == K.InstanceArray:
                    queue.extend(i for i in _flatten(m) if i.kind == K.Instance)
                elif m.kind == K.Instance:
                    queue.append(m)
        return None

    # ---- which symbol
    def signals(self, module, name):
        """The slang symbols of a signal, given by its path inside the module."""
        try:
            found = self._name(module, module.symbol.body.lookupName(name))
        except RuntimeError:                     # not a name slang can read
            return []
        return found.symbols if found else []

    def name_at(self, module, file, line, column, word, member=False):
        """The Name for a word at a place in the module's source, or None.

        `column` counts UTF-8 bytes from 1. `member`: there is a dot before the word."""
        if module.path not in self._names:
            self._names[module.path] = self._read(module)
        found = [n for text, n in self._names[module.path].get((file, line, column), ())
                 if text == word]
        if found:
            first = found[0]
            symbols = {(s.hierarchicalPath, s.location.offset): s
                       for n in found for s in n.symbols}
            return Name(first.text, module, list(symbols.values()), first.declared, first.box)
        if member:
            return None
        # Widths, the bus in bus.valid, code that is not elaborated: go by the name alone.
        try:
            return self._name(module, module.symbol.body.lookupName(word))
        except RuntimeError:                     # a keyword
            return None

    def _name(self, module, symbol):
        if symbol is None:
            return None
        if symbol.kind == K.InterfacePort:
            actual = (symbol.connection or (None, None))[0]
            return Name(symbol.name, module, [actual] if actual is not None else [], symbol)
        if symbol.kind == K.Port:
            symbol = symbol.internalSymbol
            if symbol is None:
                return None
        if symbol.kind in _CONSTANTS:
            return Name(symbol.name, module, [], symbol)
        if symbol.kind == K.ModportPort or symbol.kind in _SIGNALS:
            real = _real(symbol)
            return Name(symbol.name, module, [real], real)
        if symbol.kind in (K.Instance, K.InstanceArray):
            first = symbol
            if symbol.kind == K.InstanceArray:
                first = next(_flatten(symbol), None)
            if first is None or first.kind != K.Instance:
                return None
            if first.isInterface:
                return Name(symbol.name, module, [symbol], symbol)
            return Name(symbol.name, module, [], symbol, first.hierarchicalPath)
        if symbol.kind == K.UninstantiatedDef:
            return Name(symbol.name, module, [], symbol, symbol.hierarchicalPath)
        return None

    def _read(self, module):
        """Every identifier in the module's code that slang has resolved."""
        names = {}

        def add(loc, text, name, back=0):
            if name is not None:
                file, line, column = self.design.position(loc)
                names.setdefault((file, line, column - back), []).append((text, name))

        def visit(n):
            if isinstance(n, ast.Expression):
                if n.kind in (X.NamedValue, X.HierarchicalValue):
                    # The end, because p::x and bus.x start at the first name.
                    size = len(n.symbol.name.encode())
                    add(n.sourceRange.end, n.symbol.name, self._name(module, n.symbol), size)
                elif n.kind == X.MemberAccess:
                    # A field: traced as the whole variable, declared where the field is.
                    root = n
                    while root.kind in (X.MemberAccess, X.ElementSelect, X.RangeSelect):
                        root = root.value
                    if root.kind in (X.NamedValue, X.HierarchicalValue):
                        real, field_name = _real(root.symbol), n.member.name
                        add(n.sourceRange.end, field_name,
                            Name(real.name, module, [real], n.member), len(field_name.encode()))
            elif isinstance(n, ast.Statement) and n.kind == ast.StatementKind.VariableDeclaration:
                add(n.symbol.location, n.symbol.name, self._name(module, n.symbol))
            return ast.VisitAction.Advance

        for p in module.symbol.body.portList:
            add(p.location, p.name, self._name(module, p))
        for s in _members(module.symbol.body):
            if s.kind in (K.ContinuousAssign, K.ProceduralBlock):
                s.visit(visit)
            elif s.kind == K.PrimitiveInstance:
                for c in s.portConnections:
                    c.visit(visit)
            elif s.kind == K.Subroutine:
                for a in s.arguments:
                    add(a.location, a.name, self._name(module, a))
                s.body.visit(visit)
            elif s.kind != K.Port:
                add(s.location, s.name, self._name(module, s))
                if s.kind in (K.Net, K.Variable) and s.initializer is not None:
                    s.initializer.visit(visit)
                for i in _flatten(s) if s.kind == K.InstanceArray else [s]:
                    if i.kind == K.Instance:
                        self._connections(module, i, add, visit)
                    elif i.kind == K.UninstantiatedDef:
                        for c in i.portConnections:
                            if getattr(c, "expr", None) is not None:
                                c.expr.visit(visit)
        return names

    def _connections(self, module, instance, add, visit):
        connected = {}
        for c in instance.portConnections:
            connected[c.port.name] = c
            if c.expression is not None:
                c.expression.visit(visit)
        if instance.syntax is None:
            return
        for syntax in instance.syntax.connections:
            c = connected.get(syntax.name.valueText) if hasattr(syntax, "name") else None
            if c is None or (syntax.expr is None and c.expression is not None):
                continue                         # .x alone: the signal here, found above
            if c.port.kind == K.InterfacePort:
                actual = c.ifaceConn[0]
                name = Name(c.port.name, module, [actual] if actual is not None else [], c.port)
            else:
                name = self._name(module, c.port)
            if name is not None:
                name.box = instance.hierarchicalPath
            add(syntax.name.location, c.port.name, name)
