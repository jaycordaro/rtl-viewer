"""Places boxes in columns and routes nets between them with horizontal and vertical wires.

Columns run left to right along the signal flow. Between columns c and c+1 lies channel c, where
each net has at most one vertical run. A net that must cross a column gets a reserved row there,
so wires never pass over boxes and two nets never share a line.

No Qt in here: sizes come in on the nodes, coordinates go out on them.
"""
import math
from bisect import bisect_left, bisect_right, insort
from collections import defaultdict
from dataclasses import dataclass, field

ROW = 20                 # height of one pin
HEAD = 2                 # rows taken by a box title
GAP = 1                  # free rows around a box
TRACK = 9                # distance between vertical runs
MARGIN = 14              # free space at both sides of a channel


@dataclass(eq=False)
class Node:
    id: object
    width: float
    left: list = field(default_factory=list)      # (pin, net) per row
    right: list = field(default_factory=list)
    place: str = ""                               # "first"/"last" column for boundary ports
    box: bool = True                              # has a title and free space around it
    x: float = 0
    y: float = 0
    layer: int = 0

    @property
    def rows(self):
        return max(len(self.left), len(self.right), 1) + (HEAD if self.box else 0)

    @property
    def height(self):
        return self.rows * ROW

    def pin_y(self, i):
        return self.y + ((HEAD if self.box else 0) + i + 0.5) * ROW


@dataclass
class Wire:
    lines: list = field(default_factory=list)     # (x1, y1, x2, y2)
    dots: list = field(default_factory=list)      # junctions
    ends: list = field(default_factory=list)      # (x, y) of input pins, for arrow heads
    labels: list = field(default_factory=list)    # (x, y) where the net leaves a box


def layout(nodes, label_width):
    """Sets x, y and pin order on the nodes. Returns {net: Wire}.

    label_width(net) is the space to keep free for the net's name beside its driver.
    """
    uses = defaultdict(int)
    for n in nodes:
        for _, net in n.left + n.right:
            uses[net] += net is not None
    live = {net for net, count in uses.items() if count > 1}
    if not nodes:
        return {}

    _assign_layers(nodes, live)
    # The columns for boundary ports exist even when empty: feedback needs the channel beside them.
    last = max((n.layer for n in nodes if not n.place), default=0) + 1
    layers = [[] for _ in range(last + 1)]
    for n in nodes:
        layers[n.layer].append(n)
    _add_crossings(nodes, layers, live)
    _order(layers, live)
    _place_rows(layers, live)
    return _route(layers, live, label_width)


# ------------------------------------------------------------------ columns

def _assign_layers(nodes, live):
    inner = [n for n in nodes if not n.place]
    drivers, sinks = defaultdict(set), defaultdict(set)
    for n in inner:
        for _, net in n.right:
            if net in live:
                drivers[net].add(n)
        for _, net in n.left:
            if net in live:
                sinks[net].add(n)
    weight = defaultdict(float)
    for net, ds in drivers.items():
        for d in ds:
            for s in sinks[net]:
                if s is not d:
                    weight[d, s] += 1
    order = _flow_order(inner, weight)
    rank = {n: i for i, n in enumerate(order)}
    before = defaultdict(list)
    for d, s in weight:
        if rank[d] < rank[s]:
            before[s].append(d)
    # Longest path, but spread out columns that would become very tall.
    cap = max(4, math.ceil(math.sqrt(len(inner)) * 1.5))
    count = defaultdict(int)
    for n in order:
        n.layer = max((d.layer + 1 for d in before[n]), default=1)
        while count[n.layer] >= cap:
            n.layer += 1
        count[n.layer] += 1
    last = max((n.layer for n in inner), default=0) + 1
    for n in nodes:
        if n.place:
            n.layer = 0 if n.place == "first" else last


def _flow_order(nodes, weight):
    """Order nodes so that little weight points backwards (Eades, Lin and Smyth)."""
    out, into = defaultdict(dict), defaultdict(dict)
    for (a, b), w in weight.items():
        out[a][b] = w
        into[b][a] = w
    left, right, rest = [], [], list(nodes)

    def take(n):
        rest.remove(n)
        for b in out.pop(n, {}):
            into[b].pop(n, None)
        for a in into.pop(n, {}):
            out[a].pop(n, None)

    while rest:
        n = next((n for n in rest if not out[n]), None) if any(into[n] for n in rest) else None
        if n is not None and into[n]:
            right.append(n)
        else:
            n = next((n for n in rest if not into[n]), None)
            if n is None:
                n = max(rest, key=lambda n: sum(out[n].values()) - sum(into[n].values()))
            left.append(n)
        take(n)
    return left + right[::-1]


def _add_crossings(nodes, layers, live):
    """Reserve a row for every net in each column it has to pass through."""
    span = {}
    for n in nodes:
        for channel, pins in ((n.layer - 1, n.left), (n.layer, n.right)):
            for _, net in pins:
                if net in live:
                    lo, hi = span.get(net, (channel, channel))
                    span[net] = min(lo, channel), max(hi, channel)
    for net, (lo, hi) in span.items():
        for c in range(lo + 1, hi + 1):
            layers[c].append(Node(("cross", net, c), 0, [(None, net)], [(None, net)],
                                  box=False, layer=c))


# ------------------------------------------------------------------ order within columns

def _is_cross(n):
    return isinstance(n.id, tuple) and n.id[0] == "cross"


def _pins(layer, side, live):
    """(net, node, row index) for a column's pins on one side, top to bottom."""
    for n in layer:
        for i, (_, net) in enumerate(getattr(n, side)):
            if net in live:
                yield net, n, i


def _channel_nets(layers, c, live, position):
    """{net: ([positions at the left], [positions at the right])} for channel c."""
    found = defaultdict(lambda: ([], []))
    for net, n, i in _pins(layers[c], "right", live):
        found[net][0].append(position(n, i))
    if c + 1 < len(layers):
        for net, n, i in _pins(layers[c + 1], "left", live):
            found[net][1].append(position(n, i))
    return found


def _order(layers, live):
    top = {}

    def number(layer):
        row = 0
        for n in layer:
            top[n] = row
            row += n.rows

    def position(n, i):
        return top[n] + (HEAD if n.box else 0) + i

    def sweep(c, side):
        """Sort column c by where its pins on `side` lead."""
        channel = c - 1 if side == "left" else c
        if not 0 <= channel < len(layers) - 1:
            return
        nets = _channel_nets(layers, channel, live, position)
        far = 0 if side == "left" else 1
        wanted = {}
        for n in layers[c]:
            pins = getattr(n, side)
            goals = []
            for i, (_, net) in enumerate(pins):
                ends = nets.get(net, ((), ())) if net in live else ((), ())
                # Prefer what is across the channel; a loop back only has pins on this side.
                peers = ends[far] or [p for p in ends[1 - far] if p != position(n, i)]
                goals.append(sum(peers) / len(peers) if peers else None)
            known = [g for g in goals if g is not None]
            wanted[n] = sum(known) / len(known) if known else position(n, 0)
            filled = [g if g is not None else math.inf for g in goals]
            setattr(n, side, [pins[i] for i in sorted(range(len(pins)), key=filled.__getitem__)])
        layers[c].sort(key=wanted.__getitem__)
        number(layers[c])

    def crossings():
        total = 0
        for c in range(len(layers) - 1):
            edges = []
            for ls, rs in _channel_nets(layers, c, live, position).values():
                edges += [(a, b) for a in ls for b in rs]
            edges.sort()
            seen = []
            for _, b in edges:
                total += len(seen) - bisect_right(seen, b)
                insort(seen, b)
        return total

    def snapshot():
        return [[(n, n.left, n.right) for n in layer] for layer in layers]

    for layer in layers:
        number(layer)
    best, kept, stale = crossings(), snapshot(), 0
    for _ in range(16):
        for c in range(len(layers)):
            sweep(c, "left")
        for c in reversed(range(len(layers))):
            sweep(c, "right")
        now = crossings()
        if now < best:
            best, kept, stale = now, snapshot(), 0
        else:
            stale += 1
            if stale > 4:
                break
    for layer, saved in zip(layers, kept):
        layer[:] = [n for n, _, _ in saved]
        for n, left, right in saved:
            n.left, n.right = left, right


# ------------------------------------------------------------------ vertical placement

def _place_rows(layers, live):
    for layer in layers:
        y = 0
        for prev, n in zip([None] + layer, layer):
            y += _gap(prev, n) * ROW if prev else 0
            n.y = y
            y += n.height

    def settle(c, sides):
        wanted, weights = [], []
        nets = {s: _channel_nets(layers, c - 1 if s == "left" else c, live,
                                 lambda n, i: n.pin_y(i))
                for s in sides if 0 <= (c - 1 if s == "left" else c) < len(layers) - 1}
        for n in layers[c]:
            moves = []
            for s, found in nets.items():
                far = 0 if s == "left" else 1
                for i, (_, net) in enumerate(getattr(n, s)):
                    if net in live:
                        own = n.pin_y(i)
                        peers = found[net][far]
                        if peers:
                            moves.append(min((p - own for p in peers), key=abs)
                                         if len(peers) > 1 else peers[0] - own)
            moves.sort()
            wanted.append(n.y + (moves[len(moves) // 2] if moves else 0))
            weights.append(len(moves) + 0.1)
        _pack(layers[c], wanted, weights)

    for i in range(8):
        sides = (("left",), ("right",)) if i < 5 else (("left", "right"),) * 2
        for c in range(1, len(layers)):
            settle(c, sides[0])
        for c in reversed(range(len(layers))):
            settle(c, sides[1])
    _close_gaps([n for layer in layers for n in layer])


def _close_gaps(nodes):
    """Remove rows that are empty in every column, and start at row 0."""
    used = set()
    for n in nodes:
        top = round(n.y / ROW)
        used.update(range(top, top + n.rows + (GAP if n.box else 0)))
    row = {r: i for i, r in enumerate(sorted(used))}
    for n in nodes:
        n.y = row[round(n.y / ROW)] * ROW


def _gap(above, below):
    return GAP if above.box or below.box else 0


def _pack(layer, wanted, weights):
    """Closest positions to the wanted ones that keep the order and the gaps."""
    offsets, total = [], 0
    for prev, n in zip([None] + layer, layer):
        if prev:
            total += prev.height + _gap(prev, n) * ROW
        offsets.append(total)
    blocks = []                                   # [weighted mean, weight, members]
    for y, w, off in zip(wanted, weights, offsets):
        blocks.append([y - off, w, 1])
        while len(blocks) > 1 and blocks[-2][0] > blocks[-1][0]:
            m, w1, k = blocks.pop()
            p = blocks[-1]
            blocks[-1] = [(p[0] * p[1] + m * w1) / (p[1] + w1), p[1] + w1, p[2] + k]
    i = 0
    for mean, _, k in blocks:
        for _ in range(k):
            layer[i].y = math.floor(mean / ROW + 0.5) * ROW + offsets[i]
            i += 1


# ------------------------------------------------------------------ channels

def _route(layers, live, label_width):
    wires = defaultdict(Wire)
    x = 0
    for c, layer in enumerate(layers):
        column = max((n.width for n in layer), default=0)
        for n in layer:
            n.x = x + (column - n.width if n.place == "first" else 0)
        right_edge = x + column
        # Wires inside the column: from narrow boxes out to its edges, and straight across it.
        for net, n, i in _pins(layer, "right", live):
            y = n.pin_y(i)
            if _is_cross(n):
                wires[net].lines.append((x, y, right_edge, y))
            elif n.x + n.width < right_edge:
                wires[net].lines.append((n.x + n.width, y, right_edge, y))
        for net, n, i in _pins(layer, "left", live):
            if not _is_cross(n):
                if n.x > x:
                    wires[net].lines.append((x, n.pin_y(i), n.x, n.pin_y(i)))
                wires[net].ends.append((n.x, n.pin_y(i)))
        if c == len(layers) - 1:
            break

        labels = 0
        for net, n, i in _pins(layer, "right", live):
            if n.box:
                wires[net].labels.append((n.x + n.width, n.pin_y(i)))
                labels = max(labels, n.x + n.width + label_width(net) - right_edge)
        nets = _channel_nets(layers, c, live, lambda n, i: n.pin_y(i))
        tracks = _tracks(nets)
        if tracks is None:
            # Two nets each want the other's line. Half a row of offset removes every such clash.
            for n in layers[c + 1]:
                n.y += ROW / 2
            nets = _channel_nets(layers, c, live, lambda n, i: n.pin_y(i))
            tracks = _tracks(nets)
        first = right_edge + labels + MARGIN
        next_x = first + max(tracks.values(), default=0) * TRACK + MARGIN
        for net, (ls, rs) in nets.items():
            w = wires[net]
            ys = sorted({*ls, *rs})
            if len(ys) == 1:
                w.lines.append((right_edge if ls else next_x, ys[0],
                                next_x if rs else right_edge, ys[0]))
                continue
            tx = first + tracks[net] * TRACK
            w.lines.append((tx, ys[0], tx, ys[-1]))
            w.lines += [(right_edge, y, tx, y) for y in ls]
            w.lines += [(tx, y, next_x, y) for y in rs]
            for y in ys:
                if (y > ys[0]) + (y < ys[-1]) + (y in ls) + (y in rs) > 2:
                    w.dots.append((tx, y))
        x = next_x
    return dict(wires)


def _tracks(nets):
    """{net: track number} for nets that need a vertical run, or None if no order avoids overlap."""
    bent = {net: (sorted(ls), sorted(rs), min(ls + rs), max(ls + rs))
            for net, (ls, rs) in nets.items() if len({*ls, *rs}) > 1}
    # Where net a arrives from the left on the row where net b leaves to the right,
    # a's vertical run has to be left of b's.
    leaves = {y: net for net, (_, rs, _, _) in bent.items() for y in rs}
    after, waiting = defaultdict(set), {net: 0 for net in bent}
    for a, (ls, _, _, _) in bent.items():
        for y in ls:
            b = leaves.get(y)
            if b is not None and b != a and b not in after[a]:
                after[a].add(b)
                waiting[b] += 1

    def start(net):
        # Downward runs: lowest source leftmost. Upward runs: highest source leftmost.
        ls, rs, lo, hi = bent[net]
        l = sum(ls) / len(ls) if ls else (lo + hi) / 2
        r = sum(rs) / len(rs) if rs else (lo + hi) / 2
        return (0, l) if r < l else (1, -l)

    order, ready = [], sorted((n for n in bent if not waiting[n]), key=start)
    while ready:
        net = ready.pop(0)
        order.append(net)
        freed = []
        for b in after[net]:
            waiting[b] -= 1
            if not waiting[b]:
                freed.append(b)
        if freed:
            ready = sorted(ready + freed, key=start)
    if len(order) < len(bent):
        return None

    def inside(ys, lo, hi):
        return max(0, bisect_left(ys, hi) - bisect_right(ys, lo))

    def cost(a, b):
        """Crossings between a and b if a runs left of b."""
        la, ra, lo_a, hi_a = bent[a]
        lb, rb, lo_b, hi_b = bent[b]
        return inside(lb, lo_a, hi_a) + inside(ra, lo_b, hi_b)

    if len(order) <= 400:
        memo = {}

        def gain(a, b):
            if (a, b) not in memo:
                memo[a, b] = cost(a, b) - cost(b, a)
            return memo[a, b]

        for _ in range(len(order)):
            swapped = False
            for i in range(len(order) - 1):
                a, b = order[i], order[i + 1]
                if b not in after[a] and gain(a, b) > 0:
                    order[i], order[i + 1] = b, a
                    swapped = True
            if not swapped:
                break

    # Nets whose runs do not touch can share a track.
    tracks = {}
    for i, net in enumerate(order):
        _, _, lo, hi = bent[net]
        tracks[net] = 1 + max((tracks[o] for o in order[:i]
                               if (bent[o][2] <= hi and lo <= bent[o][3]) or net in after[o]),
                              default=-1)
    return tracks
