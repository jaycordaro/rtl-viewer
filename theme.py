"""Colours for light and dark mode, chosen from the system palette."""
from PyQt6.QtGui import QColor, QPalette

_LIGHT = dict(
    canvas="#f7f8fa", text="#1d2330", dim="#667085", port="#e6e9ef",
    wire="#7b879b", clock="#c3cad6", hot="#d9480f",
    hier="#dbe9ff", hier_edge="#3b6fc4", rtl="#dff3e4", rtl_edge="#2f8a50",
    logic="#fff4d6", logic_edge="#b98900", unresolved="#f1f1f1", unresolved_edge="#9aa0aa",
    keyword="#8b2fb0", number="#b45309", string="#17803d", comment="#7a8494",
    directive="#0f6e84", editor="#ffffff", band="#fff1c9")
_DARK = dict(
    canvas="#16181d", text="#e6e9ef", dim="#98a2b3", port="#2a2f3a",
    wire="#8592a8", clock="#4b5465", hot="#ff9248",
    hier="#1d3252", hier_edge="#6d9eeb", rtl="#1b3a27", rtl_edge="#5dbb7d",
    logic="#3d3415", logic_edge="#d9ac2b", unresolved="#26282d", unresolved_edge="#7d838d",
    keyword="#d19af0", number="#f0b072", string="#86d39c", comment="#7f8a9b",
    directive="#6cc7dc", editor="#1b1d23", band="#40381c")


for _c in (_LIGHT, _DARK):        # the parts of a schematic
    _c.update(reg=_c["rtl"], reg_edge=_c["rtl_edge"], gate=_c["logic"], gate_edge=_c["logic_edge"])


def colors(palette):
    dark = palette.color(QPalette.ColorRole.Window).lightness() < 128
    return {k: QColor(v) for k, v in (_DARK if dark else _LIGHT).items()}
