"""The left pane: boxes for modules, wires for the signals between them."""
import html

from PyQt6.QtCore import QEvent, QPointF, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import (QFont, QFontMetricsF, QPainter, QPainterPath, QPainterPathStroker, QPen,
                         QPolygonF)
from PyQt6.QtWidgets import QGraphicsItem, QGraphicsScene, QGraphicsView, QMenu

from layout import HEAD, ROW, Node, layout
from tracing import DRIVERS, LOADS, port_symbol

PAD = 9


def _font(size, bold=False):
    f = QFont()
    f.setPixelSize(size)
    f.setBold(bold)
    return f


def _short(text, limit):
    return text if len(text) <= limit else text[:limit - 1] + "…"


class _Fonts:
    def __init__(self):
        self.title, self.pin, self.net = _font(13, True), _font(11), _font(10)
        self.module = _font(11)
        self.width = {f: QFontMetricsF(getattr(self, f)).horizontalAdvance
                      for f in ("title", "module", "pin", "net")}


class BoxItem(QGraphicsItem):
    def __init__(self, box, node, colors, fonts):
        super().__init__()
        self.box, self.node, self.colors, self.fonts = box, node, colors, fonts
        self.selected = self.hover = False
        self.setPos(node.x, node.y)
        self.setZValue(2)
        self.setAcceptHoverEvents(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(self._tip())

    def _tip(self):
        b, e = self.box, html.escape
        what = {"hier": "Click to open its submodules", "rtl": "Click to show its RTL",
                "logic": "The always and assign code between the submodules. Click to show it",
                "unresolved": "No source found for this module. Click to show where it is used",
                "reg": "Click to show its code", "gate": "Click to show its code"}
        if b.kind in ("reg", "gate") and not b.where:
            what[b.kind] = "Made by Yosys when it simplified the logic; no line in the source"
        lines = [f"<b>{e(b.name)}</b> : {e(b.module)}"]
        if b.count > 1:
            lines.append(f"{b.count} identical instances")
        if b.params:
            lines.append(e(b.params))
        lines += [f".{e(p.name)}({e(_short(p.text, 60))})" for p in b.pins
                  if b.kind not in ("logic", "reg", "gate") and not p.nets]
        return "<br>".join(lines + [f"<i>{what[b.kind]}</i>"])

    def boundingRect(self):
        return QRectF(-10, -3, self.node.width + 20, self.node.height + 12)

    def shape(self):
        path = QPainterPath()
        path.addRect(QRectF(0, 0, self.node.width, self.node.height))
        return path

    def pin_at(self, pos):
        """(Pin, net key) of the row at a point inside the box, or None."""
        side = self.node.left if pos.x() < self.node.width / 2 else self.node.right
        row = int(pos.y() // ROW) - HEAD
        return side[row] if 0 <= row < len(side) else None

    def hoverEnterEvent(self, _):
        self.hover = True
        self.update()

    def hoverLeaveEvent(self, _):
        self.hover = False
        self.update()

    def paint(self, p, option, widget=None):
        c, b, w, h = self.colors, self.box, self.node.width, self.node.height
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        edge = c["hot"] if self.selected else c[b.kind + "_edge"]
        pen = QPen(edge, 2.4 if self.selected or self.hover else 1.3)
        if b.kind in ("unresolved", "logic"):
            pen.setStyle(Qt.PenStyle.DashLine)
        p.setPen(pen)
        p.setBrush(c[b.kind])
        if b.count > 1:
            p.drawRoundedRect(QRectF(6, 6, w, h), 5, 5)
        p.drawRoundedRect(QRectF(0, 0, w, h), 5, 5)

        p.setPen(c["text"])
        p.setFont(self.fonts.title)
        title = b.name + (f"  ×{b.count}" if b.count > 1 else "")
        p.drawText(QRectF(PAD, 3, w - 2 * PAD, 18), Qt.AlignmentFlag.AlignLeft, title)
        p.setPen(c["dim"])
        p.setFont(self.fonts.module)
        p.drawText(QRectF(PAD, 19, w - 2 * PAD, 16), Qt.AlignmentFlag.AlignLeft, b.module)
        if b.kind == "hier":                      # a small "has contents" sign
            p.setPen(QPen(edge, 1.3))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRect(QRectF(w - 20, 7, 7, 5))
            p.drawRect(QRectF(w - 15, 14, 7, 5))

        p.setFont(self.fonts.pin)
        for side, pins in (("left", self.node.left), ("right", self.node.right)):
            for i, (pin, _) in enumerate(pins):
                y = (HEAD + i) * ROW
                align = Qt.AlignmentFlag.AlignVCenter | (
                    Qt.AlignmentFlag.AlignLeft if side == "left" else Qt.AlignmentFlag.AlignRight)
                p.setPen(c["text"] if pin.nets else c["dim"])
                p.drawText(QRectF(PAD, y, w - 2 * PAD, ROW), align, _short(pin.name, 32))
                p.setPen(QPen(edge, 1))
                if pin.low:                       # the usual circle for an active low pin
                    p.setBrush(c["canvas"])
                    p.drawEllipse(QPointF(-4 if side == "left" else w + 4, y + ROW / 2), 4, 4)
                    continue
                p.setBrush(edge if pin.nets else c["canvas"])
                p.drawEllipse(QPointF(0 if side == "left" else w, y + ROW / 2), 2.2, 2.2)


class PortItem(QGraphicsItem):
    """A port of the module being shown, at the edge of the drawing."""

    def __init__(self, pin, node, colors, fonts):
        super().__init__()
        self.pin, self.node, self.colors, self.fonts = pin, node, colors, fonts
        self.setPos(node.x, node.y)
        self.setZValue(2)
        kind = {"in": "input", "out": "output", "inout": "inout"}[pin.dir]
        self.setToolTip(f"{kind} {pin.width} <b>{html.escape(pin.name)}</b>")

    def boundingRect(self):
        return QRectF(-1, 0, self.node.width + 2, ROW)

    def paint(self, p, option, widget=None):
        w = self.node.width
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(self.colors["dim"], 1))
        p.setBrush(self.colors["port"])
        a = 6 if self.pin.dir == "inout" else 0
        p.drawPolygon(QPolygonF([QPointF(a, 2), QPointF(w - 6, 2), QPointF(w, ROW / 2),
                                 QPointF(w - 6, ROW - 2), QPointF(a, ROW - 2),
                                 QPointF(0, ROW / 2)]))
        p.setPen(self.colors["text"])
        p.setFont(self.fonts.pin)
        p.drawText(QRectF(0, 0, w - 2, ROW), Qt.AlignmentFlag.AlignCenter,
                   _short(self.pin.name, 32))


class WireItem(QGraphicsItem):
    def __init__(self, net, wire, ends, colors, fonts, label):
        super().__init__()
        self.net, self.wire, self.colors, self.fonts = net, wire, colors, fonts
        self.ends, self.label = ends, label
        self.lit = self.hover = False
        self.path = QPainterPath()
        for x1, y1, x2, y2 in wire.lines:
            self.path.moveTo(x1, y1)
            self.path.lineTo(x2, y2)
        self.rect = self.path.boundingRect().adjusted(-8, -16, 8, 8)
        for x, _ in wire.labels:
            self.rect.setRight(max(self.rect.right(), x + 12 + fonts.width["net"](label)))
        stroker = QPainterPathStroker()
        stroker.setWidth(7)
        self.hit = stroker.createStroke(self.path)
        self.setAcceptHoverEvents(True)
        self.setToolTip(self.describe().replace("\n", "<br>"))

    def describe(self):
        e = html.escape
        drivers = [n for n, d in self.ends if d != "in"]
        sinks = [n for n, d in self.ends if d == "in"]
        return (f"<b>{e(self.net.name)}</b> {e(self.net.width)}"
                f"\nfrom {e(', '.join(drivers) or 'nothing in this view')}"
                f"\nto {e(', '.join(sinks) or 'nothing in this view')}")

    def boundingRect(self):
        return self.rect

    def shape(self):
        return self.hit

    def hoverEnterEvent(self, _):
        self.hover = True
        self._restack()

    def hoverLeaveEvent(self, _):
        self.hover = False
        self._restack()

    def light(self, on):
        self.lit = on
        self._restack()

    def _restack(self):
        self.setZValue(1 if self.lit or self.hover else 0)
        self.update()

    def paint(self, p, option, widget=None):
        hot = self.lit or self.hover
        color = self.colors["hot" if hot else "clock" if self.net.is_clock_reset else "wire"]
        p.setPen(QPen(color, (2.2 if self.net.width else 1.1) + hot * 0.8))
        for x1, y1, x2, y2 in self.wire.lines:
            p.drawLine(QPointF(x1, y1), QPointF(x2, y2))
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)
        for x, y in self.wire.dots:
            p.drawEllipse(QPointF(x, y), 3, 3)
        for x, y in self.wire.ends:
            p.drawPolygon(QPolygonF([QPointF(x - 1, y), QPointF(x - 8, y - 3.5),
                                     QPointF(x - 8, y + 3.5)]))
        p.setPen(self.colors["hot" if hot else "dim"])
        p.setFont(self.fonts.net)
        for x, y in self.wire.labels:
            p.drawText(QPointF(x + 8, y - 3), self.label)


class Diagram(QGraphicsView):
    box_clicked = pyqtSignal(object)          # Box
    source_wanted = pyqtSignal(object)        # Box, from the context menu
    use_wanted = pyqtSignal(object)           # Box, from the context menu
    asm_wanted = pyqtSignal(object)           # Box, from the context menu
    trace_wanted = pyqtSignal(str, object, str)     # name, slang symbols, DRIVERS or LOADS
    schematic_wanted = pyqtSignal(object)     # Box, from the context menu
    logic_wanted = pyqtSignal(object)         # Net, from the context menu
    message = pyqtSignal(str)

    def __init__(self, colors):
        super().__init__()
        self.colors = colors
        self.fonts = _Fonts()
        self.setScene(QGraphicsScene(self))
        self.setBackgroundBrush(colors["canvas"])
        self.setFrameShape(QGraphicsView.Shape.NoFrame)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        self.boxes, self.wires, self.nets = [], [], {}
        self.can_show_asm = lambda: False         # set by the window
        self._press = None
        self._fitted = True

    # ---- building
    def show_contents(self, contents, clocks=True):
        """Draw one module's contents. Without `clocks`, clock and reset nets are left out."""
        nets = self.nets = contents.nets
        fonts = self.fonts

        def net_of(key):
            return key if clocks or key is None or not nets[key].is_clock_reset else None

        def rows(pins):
            return [(p, net_of(k)) for p in pins for k in (p.nets or [None])
                    if k is None or net_of(k)]

        nodes, items, ends = [], [], {}
        for b in contents.boxes:
            left = rows([p for p in b.pins if p.dir == "in"])
            right = rows([p for p in b.pins if p.dir != "in"])

            def widest(side):
                return max((fonts.width["pin"](_short(p.name, 32)) for p, _ in side), default=0)
            title = b.name + (f"  ×{b.count}" if b.count > 1 else "")
            width = max(widest(left) + widest(right) + 24, 90,
                        fonts.width["title"](title) + (24 if b.kind == "hier" else 0),
                        fonts.width["module"](b.module)) + 2 * PAD
            node = Node(b.id, width, left, right)
            nodes.append(node)
            items.append((b, node))
            for p, k in left + right:
                if k:
                    ends.setdefault(k, []).append((f"{b.name}.{p.name}", p.dir))
        for p in contents.ports:
            r = rows([p])
            if not r:
                continue
            width = fonts.width["pin"](_short(p.name, 32)) + 24
            first = p.dir == "in"
            nodes.append(Node(("port", p.name), width, [] if first else r, r if first else [],
                              place="first" if first else "last", box=False))
            items.append((p, nodes[-1]))
            for _, k in r:
                if k:       # seen from inside, an input port drives
                    ends.setdefault(k, []).append((f"port {p.name}", "out" if first else "in"))

        def label(key):
            n = nets[key]
            return _short(n.name, 28) + (f" {n.width}" if n.width.startswith("[") else "")

        wires = layout(nodes, lambda k: fonts.width["net"](label(k)) + 10)

        scene = QGraphicsScene(self)
        self.boxes, self.wires = [], []
        for key, wire in wires.items():
            item = WireItem(nets[key], wire, ends[key], self.colors, fonts, label(key))
            scene.addItem(item)
            self.wires.append(item)
        for thing, node in items:
            if node.box:
                item = BoxItem(thing, node, self.colors, fonts)
                self.boxes.append(item)
            else:
                item = PortItem(thing, node, self.colors, fonts)
            scene.addItem(item)
        if not items:
            scene.addText(contents.note).setDefaultTextColor(self.colors["dim"])
        old = self.scene()
        self.setScene(scene)
        old.deleteLater()
        r = scene.itemsBoundingRect()
        scene.setSceneRect(r.adjusted(-40, -40, 40, 40))
        self.fit()

    # ---- selection
    def select(self, box_id):
        for item in self.boxes:
            item.selected = item.box.id == box_id
            item.update()

    def reveal(self, signals, box_path):
        """Highlight signals, given by their full paths, and the box of an instance.

        Returns whether any of the signals is drawn."""
        box = next((i.box for i in self.boxes if box_path in i.box.paths), None)
        self.select(box.id if box else None)
        holders = [i for i in self.boxes          # registers and memories, in a schematic
                   if i.box.kind == "reg" and any(s in signals for s in i.box.paths)]
        for item in holders:
            item.selected = True
        keys = {k for k, n in self.nets.items()
                for path in [s.hierarchicalPath for s in n.symbols] + n.paths
                for signal in signals if signal == path
                or signal.startswith((path + ".", path + "["))}
        if box:                                   # a port of the box
            keys |= {k for p in box.pins if f"{box_path}.{p.name}" in signals for k in p.nets}
        for w in self.wires:
            w.light(w.net.key in keys)
        return bool(holders) or any(w.lit for w in self.wires)

    def light_nets(self, keys):
        for w in self.wires:
            w.light(w.net.key in keys)

    def light(self, wire):
        for w in self.wires:
            w.light(w is wire)
        self.message.emit(wire.describe().replace("\n", " &nbsp; ") if wire else "")

    def _item(self, pos, kind):
        return next((i for i in self.items(pos) if isinstance(i, kind)), None)

    # ---- mouse and zoom
    def fit(self):
        self._fitted = True
        r = self.scene().sceneRect()
        self.fitInView(r, Qt.AspectRatioMode.KeepAspectRatio)
        if self.transform().m11() > 1.25:         # do not blow up a small drawing
            self.resetTransform()
            self.scale(1.25, 1.25)
            self.centerOn(r.center())

    def zoom(self, factor):
        if 0.03 < self.transform().m11() * factor < 6:
            self._fitted = False
            self.scale(factor, factor)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._fitted:
            self.fit()

    def wheelEvent(self, event):
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:     # Cmd on a Mac
            self.zoom(1.0015 ** event.angleDelta().y())
        else:
            self._fitted = False
            super().wheelEvent(event)

    def viewportEvent(self, event):
        if event.type() == QEvent.Type.NativeGesture \
                and event.gestureType() == Qt.NativeGestureType.ZoomNativeGesture:
            self.zoom(1 + event.value())
            return True
        return super().viewportEvent(event)

    def mousePressEvent(self, event):
        self._press = event.position() if event.button() == Qt.MouseButton.LeftButton else None
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        press, self._press = self._press, None
        if press is None or event.button() != Qt.MouseButton.LeftButton:
            return
        if (event.position() - press).manhattanLength() > 5:
            self._fitted = False                  # that was a drag
            return
        pos = event.position().toPoint()
        box = self._item(pos, BoxItem)
        if box:
            self.box_clicked.emit(box.box)
        else:
            self.light(self._item(pos, WireItem))

    def contextMenuEvent(self, event):
        menu = self.menu_at(event.pos())
        if menu:
            menu.exec(event.globalPos())

    def menu_at(self, pos):
        box, port = self._item(pos, BoxItem), self._item(pos, PortItem)
        wire = self._item(pos, WireItem)
        if box:
            return self.menu_for(box.box, box.pin_at(box.mapFromScene(self.mapToScene(pos))))
        if port:
            menu = self._trace_menu(QMenu(self), *self._nets_target(port.pin.nets))
            return self._logic_menu(menu, port.pin.nets)
        if wire:
            self.light(wire)
            menu = self._trace_menu(QMenu(self), *self._nets_target([wire.net.key]))
            return self._logic_menu(menu, [wire.net.key])
        return None

    def _nets_target(self, keys):
        """(name, symbols) to trace for some nets."""
        return ", ".join(self.nets[k].name for k in keys), \
            [s for k in keys for s in self.nets[k].symbols]

    def _pin_target(self, box, pin, key):
        # From inside the instance, so that only the bits connected to this pin are followed.
        if box.target and box.kind != "logic" and box.count == 1:
            symbol = port_symbol(box.target, pin.name)
            if symbol is not None:
                return f"{box.name}.{pin.name}", [symbol]
        return self._nets_target([key] if key else [])

    def _trace_menu(self, menu, name, symbols):
        if symbols:
            shown = _short(name, 40).replace("&", "&&")
            for text, direction in (("Trace drivers of ", DRIVERS), ("Trace loads of ", LOADS)):
                menu.addAction(text + shown, lambda d=direction:
                               self.trace_wanted.emit(name, symbols, d))
        return menu

    def _logic_menu(self, menu, keys):
        if len(keys) == 1:
            net = self.nets[keys[0]]
            shown = _short(net.name or "this wire", 40).replace("&", "&&")
            menu.addAction(f"Show the logic around {shown}", lambda: self.logic_wanted.emit(net))
        return menu

    def menu_for(self, box, row=None):
        """`row`: the (Pin, net key) under the mouse, if any."""
        menu = QMenu(self)
        if row:
            self._trace_menu(menu, *self._pin_target(box, *row))
        keys = [row[1]] if row and row[1] else []
        if not keys and box.kind in ("reg", "gate"):
            keys = [k for p in box.pins if p.dir == "out" for k in p.nets]
        self._logic_menu(menu, keys)
        if menu.actions():
            menu.addSeparator()
        if box.target:
            menu.addAction("Show RTL", lambda: self.source_wanted.emit(box))
            menu.addAction("Show schematic", lambda: self.schematic_wanted.emit(box))
        if box.where:
            cell = box.kind in ("reg", "gate")
            menu.addAction("Show its code" if cell else "Show where it is instantiated",
                           lambda: self.use_wanted.emit(box))
        if box.target and self.can_show_asm():
            menu.addSeparator()
            menu.addAction("View as ASM + datapath", lambda: self.asm_wanted.emit(box))
        return menu
