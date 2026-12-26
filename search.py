"""Finds modules, instances and signals by name.

    finder = Finder(design)
    entries, total = finder.find("u_tx.sh", near="soc_top.u_uart")

The hierarchy is walked once, at the first search. No Qt in here.
"""
import re
from dataclasses import dataclass, field

from model import K, Module, _children, _flatten, _is_interface, _members

LIMIT = 300                  # entries returned
MODULE, INSTANCE, INTERFACE, SIGNAL = "module", "instance", "interface", "signal"
_ORDER = {MODULE: 0, INSTANCE: 1, INTERFACE: 2, SIGNAL: 3}


@dataclass(eq=False)
class Place:
    """An instance, or a use of a module that has no source."""
    path: str
    symbol: object

    def module(self, design):
        """The model.Module, or None without source."""
        return Module(design, self.symbol) if self.symbol.kind == K.Instance else None


@dataclass
class Entry:
    kind: str
    name: str                # for an instance or signal: relative to the module it is in
    module: str              # the module's name, or for a signal that of the module it is in
    places: list = field(default_factory=list)   # Place of the instance, or where the signal is
    definition: object = None                    # slang symbol, for a module


class Finder:
    def __init__(self, design):
        self.design = design
        self._entries = None

    def find(self, text, near=""):
        """([Entry], how many there are in all), best first. `*` and `?` are wildcards.

        With a dot, `text` is looked for in full paths. The places of an entry are sorted by how
        close they are to the instance path `near`."""
        text = text.strip()
        if not text:
            return [], 0
        if self._entries is None:
            self._entries = self._read()
        wanted, dotted = _pattern(text), "." in text
        tail = _pattern(text.rpartition(".")[2])
        found = []
        for e in self._entries:
            places = e.places
            m = wanted.search(e.name)
            if m is None and dotted and e.kind != MODULE and (tail.search(e.name)):
                # The last part in the name, so that u_tx does not bring up all that is inside it.
                ends = [p for p in places if self._ends(e, p, wanted, tail)]
                if not ends:
                    continue
                places, rank = ends, (1, 0)
            elif m is None:
                continue
            else:
                whole = m.span() == (0, len(e.name))
                starts = m.start() == 0 or not e.name[m.start() - 1].isalnum()
                rank = (0 if whole else 1, 0 if starts else 1)
            found.append(((*rank, _ORDER[e.kind], len(e.name), e.name.lower(), e.module), e, places))
        found.sort(key=lambda f: f[0])
        return [Entry(e.kind, e.name, e.module,
                      sorted(places, key=lambda p: -_shared(p.path, near)), e.definition)
                for _, e, places in found[:LIMIT]], len(found)

    @staticmethod
    def _ends(entry, place, wanted, tail):
        path = place.path + "." + entry.name if entry.kind == SIGNAL else place.path
        return any(tail.search(path, m.start()) and "." not in path[m.end():]
                   for m in wanted.finditer(path))

    def _read(self):
        entries = {d.name: Entry(INTERFACE if d.definitionKind.name == "Interface" else MODULE,
                                 d.name, d.name, [], d) for d in self.design.definitions()}
        definitions, instances, signals = dict(entries), [], {}

        def visit(symbol, name):
            place = Place(symbol.hierarchicalPath, symbol)
            module = symbol.definition.name
            if module in definitions:
                definitions[module].places.append(place)
            instances.append(Entry(INTERFACE if symbol.isInterface else INSTANCE, name, module,
                                   [place]))
            start = len(place.path) + 1
            for s in _members(symbol.body):
                if s.kind in (K.Net, K.Variable):
                    key = module, s.hierarchicalPath[start:]
                    if key not in signals:
                        signals[key] = Entry(SIGNAL, key[1], module)
                    signals[key].places.append(place)
                elif _is_interface(s):
                    for i in _flatten(s) if s.kind == K.InstanceArray else [s]:
                        visit(i, i.hierarchicalPath[start:])
            for s in _children(symbol.body):
                path = s.hierarchicalPath
                if s.kind == K.Instance:
                    visit(s, path[start:])
                else:
                    instances.append(Entry(INSTANCE, path[start:], s.definitionName,
                                           [Place(path, s)]))
        for top in self.design.tops:
            visit(top.symbol, top.path)
        return [*entries.values(), *instances, *signals.values()]


def _pattern(text):
    text = re.escape(text).replace(r"\*", ".*").replace(r"\?", ".")
    return re.compile(text, re.I)


def _shared(a, b):
    """How many leading steps two paths have in common."""
    count = 0
    for x, y in zip(a.split("."), b.split(".")):
        if x != y:
            break
        count += 1
    return count
