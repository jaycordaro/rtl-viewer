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

- The tree on the left opens any instance. The box above it finds modules, instances and signals. See
  below.
- Click a wire to highlight it and list what it connects. Hover for a tooltip.
- Right-click a box for its RTL or the place where it is instantiated.
- Right-click a wire, a pin or a port to trace its drivers or loads. See below.
- Click a signal or instance name in the source to highlight it in the diagram. See below.
- With Yosys installed, right-click a box and choose "Show schematic" for the registers, muxes and
  operators inside, or a signal and "Show the logic around" it. See below.
- With [asm2rtl](https://github.com/jaycordaro/asm2rtl) installed, right-click a box and choose
  "View as ASM + datapath" to open its state machine as a chart. See below.
- Drag to pan; pinch or Cmd+scroll to zoom; Cmd+0 fits the diagram.
- Cmd+[ goes back, Cmd+Up goes to the enclosing module, Cmd+R reads the files again.
- Identical instances from a generate loop or instance array share one box. "Expand arrays" splits them.
- An interface is drawn as one thick wire.

## Hierarchy and search

The tree follows the diagram. Click an instance to open it; one without submodules is selected in the
diagram of its parent. Cmd+B hides the panel.

Cmd+P goes to the search box. Return opens the first result, the arrow keys reach the others.

- Type part of a name, in any case: `valid`. `*` and `?` are wildcards.
- With a dot it is part of a path: `u_tx.sh` finds `sh` in `u_tx`, `u_cpu.` lists what is in `u_cpu`.
- A signal in several instances of a module is one result. It opens in the instance nearest to the one
  shown; add part of the path to choose another.
- Parameters, types, functions and variables local to a block are not found.
- At most 300 results are listed.

## Trace drivers and loads

A trace follows the signal through ports, up and down the hierarchy, to the code that assigns it
(drivers) or reads it (loads). The places are listed below the source. Click one to see its line, with
the signal highlighted in the diagram it belongs to. A single result opens at once; Back returns.

- Tracing a pin follows only the bits connected to it: a pin on `sync[4]` leads to the driver of bit 4.
  Tracing a wire covers the whole signal.
- A trace stops at the first `assign` or `always`, or at an expression in a port connection such as
  `.d(~q)`. It does not go on to the signals used there.
- Loads are searched from the traced point onwards, not on other branches of the same net.
- An index that is not constant counts as the whole signal.
- Assignments by hierarchical reference from another module (`u_x.sig = 1`) are not found.
- A list ends after about 2000 places.

## From the source to the diagram

- Click a signal, port or instance name to highlight it. The diagram that shows it opens if needed;
  Back returns. A signal used only inside one module has no wire, so its box is selected instead.
- Right-click a name for its declaration, drivers and loads. Cmd+click goes to the declaration. This
  also works for signals inside a plain RTL module, which are in no diagram.
- Code belongs to one instance: the one you opened it from, or else the nearest that uses the module.
  The status bar names it. Code of a module that is not instantiated does nothing.
- A struct field stands for the whole variable. Type, function and module names do nothing.

## Schematics

A schematic of a module may be viewed by right clicking the mouse and selecting 'Show schematic' 
This requires [Yosys](https://github.com/YosysHQ/yosys) 0.67 or later: `pip install yowasp-yosys` in the
viewer's environment or in a `.venv` beside `sv_viewer.py`, or a `yosys` on the path. `$YOSYS` can name another one.

"Show schematic" compiles the module as it is used in the design, with its parameters. Registers and
memories are green, operators yellow. Click one to see its code.

- A pin says what its wire cannot: `A = 8'h80` is a constant, `B = sh[0]` one bit of the wire. A circle
  marks an active low pin or a falling clock edge.
- "Show the logic around" a signal shows what computes it and what uses it, up to the next registers,
  memories, instances and ports. It is in the menus of wires, pins, ports, registers and names in the
  source. Pins that lead out of the view name the signal there.
- A schematic of more than 300 cells is not drawn; look at the logic around a signal instead. That view
  stops at the nearest 120 cells.
- Yosys simplifies: it removes constant and unused logic, and turns "keep the old value" into a
  register's enable. Some cells it synthesizes have no line in the source.
- Delays, `initial` blocks and assertions are left out. Modules without source are empty boxes.
- If other code stops the design from compiling, the module is compiled alone. The status bar says so.
- A module with an interface port that names no modport is drawn as part of the module around it.

## View as ASM + datapath

The option appears when an asm2rtl folder is found beside this one, in your home folder, or where the
`ASM2RTL` environment variable points to the asm2rtl location. asm2rtl runs in its own `.venv` if it has one.

The module opens as a new chart in asm2rtl. asm2rtl can draw datapath operations in the different states as register transfers in the
chart's boxes; what does not depend on the state is under Other logic. Currently, asm2rtl does not fill its Data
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

- `model.py` reads the design with slang
- `layout.py` places and routes
- `diagram.py` and `source_view.py` are the two panes
- `tracing.py` finds drivers and loads
- `trace_view.py` lists them
- `source_index.py` finds what a name in the source stands for
- `search.py` finds names
- `nav_view.py` is the panel with the tree
- `sv_viewer.py` is the window
- `asm_link.py` starts asm2rtl
- `yosys_link.py` runs Yosys and `netlist.py` turns its result into a schematic

Tests: `python -m pytest tests` (needs pytest).
