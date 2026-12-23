# SV Viewer

Browse a SystemVerilog codebase as block diagrams: modules are boxes, signals are the wires between them.

    python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
    .venv/bin/python sv_viewer.py examples/soc          # a folder
    .venv/bin/python sv_viewer.py rtl.f -D SYNTHESIS    # a .f file list; -I adds an include folder

## Usage
![Project Screenshot](images/ex_top.png)
| Box | Click |
|---|---|
| Blue: has submodules | opens it and shows them |
| Green: plain RTL | shows its file on the right |
| Yellow, dashed: "RTL in this module" | shows the enclosing module's file |
| Grey, dashed: no source found | shows the line where it is instantiated |

The yellow box stands for the module's own `always` and `assign` code, so signals that pass through it
have somewhere to go.

- Click a wire to highlight it and list what it connects. Hover for a tooltip.
- Right-click a box for its RTL or the place where it is instantiated.
- Drag to pan; pinch or Cmd+scroll to zoom; Cmd+0 fits the diagram.
- Cmd+[ goes back, Cmd+Up goes to the enclosing module, Cmd+R reads the files again.
- Identical instances from a generate loop or instance array share one box. "Expand arrays" splits them.
- An interface is drawn as one thick wire.

## Limits

- A net is drawn per signal, not per bit: all slices of `sync[4:0]` are one wire.
- "Clocks and resets" goes by name (`clk`, `clock`, `rst`, `reset`).
- For modules without source, port directions are a guess.

## Code

`model.py` reads the design with slang, `layout.py` places and routes, `diagram.py` and `source_view.py`
are the two panes, `sv_viewer.py` is the window. Tests: `python -m pytest tests` (needs pytest).
