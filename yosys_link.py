"""Compiles one module with Yosys, if that is installed, and returns its netlist.

    compiler = Compiler()
    compiler.done.connect(...)           # model.Module, netlist from Yosys's JSON, note
    compiler.failed.connect(...)         # model.Module, reason
    compiler.start(module)

The whole design is elaborated, so that the module gets the parameters and interfaces of its place in
it. If other code stops that, the module is compiled alone where this gives the same result.
"""
import importlib.util
import json
import os
import re
import shutil
import sys
from pathlib import Path

from PyQt6.QtCore import QObject, QProcess, QTemporaryDir, pyqtSignal

from model import K, Module, _children

NOT_FOUND = """Schematics need Yosys 0.67 or later. Either install it in the Python that runs this program:

    "{python}" -m pip install yowasp-yosys

or in a .venv folder beside sv_viewer.py, or install Yosys itself (for example: brew install yosys). $YOSYS can name the program to use.""".format(python=sys.executable)

# Registers with their enables and resets, constants removed, and each memory as one cell. This is
# `opt` without opt_merge, which would draw two registers that hold the same value as one.
_TIDY = """opt_expr -mux_bool
opt_muxtree
opt_reduce
opt_dff
opt_clean
"""
_SCRIPT = """read_slang -f options.f
cd {name}
proc
""" + 3 * _TIDY + """memory_collect
opt_clean
write_json -selected netlist.json
"""


def programs():
    """The ways to start Yosys, best first: [[program, argument, ...]]."""
    found = []
    if os.environ.get("YOSYS"):
        found.append([os.environ["YOSYS"]])
    if shutil.which("yosys"):
        found.append([shutil.which("yosys")])
    if importlib.util.find_spec("yowasp_yosys"):
        found.append([sys.executable, "-c", "import sys, yowasp_yosys as y; "
                                            "sys.exit(y.run_yosys(sys.argv[1:]))"])
    # The viewer may run in another environment than the one Yosys was installed in.
    here = Path(__file__).resolve().parent
    places = [here / env / script for env in (".venv", "venv")
              for script in ("bin/yowasp-yosys", "Scripts/yowasp-yosys.exe")]
    places.append(shutil.which("yowasp-yosys"))
    return found + [[str(p)] for p in places if p and Path(p).is_file()]


def _quote(text):
    return '"' + str(text).replace("\\", "\\\\").replace('"', '\\"') + '"'


def _overridden(instance):
    return [p for p in instance.body
            if p.kind in (K.Parameter, K.TypeParameter) and p.isOverridden and not p.isLocalParam]


def can_stand_alone(module):
    """Whether compiling the module by itself gives the same netlist as in the design.

    Not with type parameters or with an interface that has parameters: they cannot be passed on."""
    if any(p.kind == K.TypeParameter for p in _overridden(module.symbol)):
        return False
    for port in module.symbol.body.portList:
        if port.kind == K.InterfacePort:
            actual = (port.connection or (None,))[0]
            if actual is None or actual.kind != K.Instance or _overridden(actual):
                return False
    return True


def stubs(design):
    """Empty modules for the ones whose source is missing. Port directions are a guess."""
    missing = {}                 # module name -> (parameter names, {port: (direction, width)})

    def visit(symbol):
        unknown = []
        for s in _children(symbol.body):
            if s.kind == K.UninstantiatedDef:
                unknown.append(s)
            else:
                visit(s)
        if not unknown:
            return
        boxes = {b.id: b for b in Module(design, symbol).contents(True).boxes}
        for s in unknown:
            params, ports = missing.setdefault(s.definitionName, ({}, {}))
            values = getattr(s.syntax.parent, "parameters", None) if s.syntax is not None else None
            for i, p in enumerate(getattr(values, "parameters", None) or ()):
                if hasattr(p, "name") or hasattr(p, "expr"):
                    params[p.name.valueText if hasattr(p, "name") else f"P{i + 1}"] = None
            pins = boxes[s.hierarchicalPath].pins if s.hierarchicalPath in boxes else []
            for i, c in enumerate(s.portConnections):
                name = s.portNames[i] or f"port_{i + 1}"
                expr = getattr(c, "expr", None)
                width = expr.type.bitstreamWidth if expr is not None else 0
                out = i < len(pins) and pins[i].dir == "out"
                was = ports.get(name, (False, 1))
                ports[name] = (was[0] or out, max(was[1], width))
    for top in design.tops:
        visit(top.symbol)

    text = ""
    for name, (params, ports) in missing.items():
        shown = f" #({', '.join(f'parameter {p} = 0' for p in params)})" if params else ""
        pins = ", ".join(f"{'output' if out else 'input'} logic [{width - 1}:0] {port}"
                         for port, (out, width) in ports.items())
        text += f"(* blackbox *) module {name}{shown} ({pins}); endmodule\n"
    return text


def options(module, alone=False):
    """The slang options that read the design, one on each line."""
    design = module.design
    top = module.module if alone else module.path.split(".")[0]
    lines = ["--threads 1",              # the build of Yosys for Python has no threads
             "--best-effort-hierarchy", "--allow-toplevel-iface-ports",
             "--ignore-timing", "--ignore-initial", "--ignore-assertions", f"--top {_quote(top)}"]
    if design.single_unit:
        lines.append("--single-unit")
    if alone:
        lines += [f"-G {_quote(f'{name}={value}')}" for name, value in module.overrides().items()]
    lines += [f"-D {_quote(d)}" for d in design.defines]
    lines += [f"-I {_quote(Path(d).resolve())}" for d in design.incdirs]
    lines += [_quote(f) for f in design.files]
    return "\n".join(lines) + "\n"


def source_file(design, name):
    """The real path of a file as Yosys names it: its Python build drops the leading slash."""
    if os.path.isabs(name):
        return name
    return next((f for f in design.files if f.lstrip("/") == name), "/" + name)


def _reason(design, output):
    """The errors in Yosys's output, with full file names."""
    lines = [line for line in dict.fromkeys(output.splitlines()) if "ERROR" in line]
    if len(lines) > 1:
        lines = [line for line in lines if "see full log for details" not in line]
    for f in design.files:
        lines = [re.sub(rf"^/?{re.escape(f.lstrip('/'))}:", f"{Path(f).name}:", line)
                 for line in lines]
    more = f"\n… and {len(lines) - 8} more" if len(lines) > 8 else ""
    return "\n".join(lines[:8]) + more or output.strip()[-1000:] or "Yosys stopped without a message"


class Compiler(QObject):
    done = pyqtSignal(object, object, str)
    failed = pyqtSignal(object, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._process = self._folder = None
        self._stubs = (None, "")                 # for which design, text

    @property
    def running(self):
        return self._process is not None

    def start(self, module):
        """Compile a module; stops a compilation that is still running."""
        self.cancel()
        self._programs = programs()
        if not self._programs:
            self.failed.emit(module, NOT_FOUND)
            return
        self._why = None                         # why the whole design did not compile
        self._run(module, alone=False)

    def cancel(self):
        process, self._process = self._process, None
        if process is not None:
            process.blockSignals(True)
            process.kill()
            process.waitForFinished(2000)
            process.deleteLater()

    def _run(self, module, alone):
        design = module.design
        if self._stubs[0] is not design:
            self._stubs = design, stubs(design)
        self._folder = QTemporaryDir()
        folder = Path(self._folder.path())
        text = options(module, alone)
        if self._stubs[1]:
            (folder / "stubs.sv").write_text(self._stubs[1], encoding="utf-8")
            text += "stubs.sv\n"
        name = module.module if alone or "." not in module.path else f"{module.module}${module.path}"
        (folder / "options.f").write_text(text, encoding="utf-8")
        (folder / "script.ys").write_text(_SCRIPT.format(name=name), encoding="utf-8")

        process = self._process = QProcess(self)
        process.setWorkingDirectory(str(folder))
        process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        process.finished.connect(lambda code, status: self._finished(
            module, alone, code == 0 and status == QProcess.ExitStatus.NormalExit))
        process.errorOccurred.connect(
            lambda error: error == QProcess.ProcessError.FailedToStart
            and self._finished(module, alone, False, process.errorString()))
        program, *arguments = self._programs[0]
        process.start(program, [*arguments, "-Q", "-q", "-s", "script.ys"])

    def _finished(self, module, alone, ok, problem=""):
        process, self._process = self._process, None
        output = problem or bytes(process.readAll()).decode(errors="replace")
        process.deleteLater()
        if ok:
            try:
                text = (Path(self._folder.path()) / "netlist.json").read_text(encoding="utf-8")
                data, = json.loads(text)["modules"].values()
            except (OSError, ValueError) as e:
                self.failed.emit(module, f"Cannot read what Yosys wrote: {e}")
                return
            note = "compiled alone, because the whole design does not compile" if alone else ""
            self.done.emit(module, data, note)
            return
        if "No such command: read_slang" in output or problem:       # too old, or did not start
            if len(self._programs) > 1:
                self._programs.pop(0)
                self._run(module, alone)
                return
            if not problem:
                output = f"ERROR: {self._programs[0][0]} is too old.\n{NOT_FOUND}"
                self.failed.emit(module, output.removeprefix("ERROR: "))
                return
        if "No such module" in output:           # Yosys made it part of its parent
            self.failed.emit(module, f"Yosys can only draw {module.module} as part of the module "
                             "around it, usually because an interface port names no modport. "
                             "Its logic is in the schematic of that module.")
            return
        if alone or "." not in module.path or not can_stand_alone(module):
            self.failed.emit(module, self._why or _reason(module.design, output))
            return
        self._why = _reason(module.design, output)
        self._run(module, alone=True)
