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
- With [asm2rtl](https://github.com/jaycordaro/asm2rtl) installed, right-click a box and choose
  "View as ASM + datapath" to open its state machine as a chart. See below.
- Drag to pan; pinch or Cmd+scroll to zoom; Cmd+0 fits the diagram.
- Cmd+[ goes back, Cmd+Up goes to the enclosing module, Cmd+R reads the files again.
- Identical instances from a generate loop or instance array share one box. "Expand arrays" splits them.
- An interface is drawn as one thick wire.

## View as ASM + datapath

The option appears when an asm2rtl folder is found beside this one, in your home folder, or where the
`ASM2RTL` environment variable points. asm2rtl runs in its own `.venv` if it has one.

The module opens as a new chart in asm2rtl. Datapath operations are drawn as register transfers in the
chart's boxes; what does not depend on the state is under Other logic. asm2rtl does not fill its Data
plane tab from RTL.

- The module needs a state machine that asm2rtl can read. If it has none, you get asm2rtl's reason.
- Ports must be plain vectors: no enums, structs or interfaces.
- The chart's parameters have the values of the instance you clicked, and `-D` and `-I` apply. Macros
  that are only defined in another source file, without an include, are not found.

## Limits

- A net is drawn per signal, not per bit: all slices of `sync[4:0]` are one wire.
- "Clocks and resets" goes by name (`clk`, `clock`, `rst`, `reset`).
- For modules without source, port directions are a guess.

## Code

`model.py` reads the design with slang, `layout.py` places and routes, `diagram.py` and `source_view.py`
are the two panes, `sv_viewer.py` is the window, `asm_link.py` starts asm2rtl. Tests: `python -m pytest tests` (needs pytest).
