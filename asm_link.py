"""Opens a module in asm2rtl (https://github.com/jaycordaro/asm2rtl), if that is installed.

asm2rtl runs as its own program with its own Python environment. This file is also the script that
is run there:   python asm_link.py [--check] ASM2RTL_FOLDER REQUEST
where REQUEST is JSON with the module, its files, and the defines, incdirs and params to read it with.
"""
import importlib.util
import inspect
import json
import os
import sys
from pathlib import Path


def find():
    """The asm2rtl folder, or None. $ASM2RTL wins; then beside this program, then the home folder."""
    places = [Path(__file__).resolve().parent.parent / "asm2rtl", Path.home() / "asm2rtl"]
    if os.environ.get("ASM2RTL"):
        places.insert(0, Path(os.environ["ASM2RTL"]).expanduser())
    spec = importlib.util.find_spec("asm2rtl")
    if spec and spec.origin:
        places.append(Path(spec.origin).parent)
    return next((p for p in places
                 if (p / "asm2rtl.py").is_file() and (p / "rtl2asm.py").is_file()), None)


def request(module):
    """What to convert, for a model.Module."""
    return dict(module=module.module, files=module.files(), defines=module.design.defines,
                incdirs=[str(d) for d in module.design.incdirs], params=module.overrides())


def command(folder, wanted, check=False):
    """(program, arguments) that converts the module and opens it, or only tries the conversion."""
    pythons = [folder / env / python for env in (".venv", "venv")
               for python in ("bin/python", "Scripts/python.exe")]
    python = next((p for p in pythons if p.is_file()), sys.executable)
    return str(python), [str(Path(__file__).resolve()), *(["--check"] if check else []),
                         str(folder), json.dumps(wanted)]


def main():
    args = sys.argv[1:]
    check = args[0] == "--check"
    folder, wanted = args[check:]
    wanted = json.loads(wanted)
    module, files = wanted.pop("module"), wanted.pop("files")
    sys.path[0] = folder                 # asm2rtl's modules, not the ones beside this file
    if check:
        try:
            from rtl2asm import convert_files
            from rtl_read import load
            if "params" not in inspect.signature(load).parameters:
                raise ValueError(f"The asm2rtl in {folder} is too old for this. Please update it.")
            convert_files(files, module, **wanted)
        except (ImportError, OSError, ValueError) as e:
            print(e, file=sys.stderr, flush=True)
            os._exit(3)                  # skips slang's leak report, which would follow the message
        os._exit(0)

    import asm2rtl
    from PyQt6.QtCore import QTimer
    from PyQt6.QtWidgets import QApplication
    sys.excepthook = asm2rtl.report_error
    app = QApplication(sys.argv[:1])
    app.setApplicationName("asm2rtl")
    window = asm2rtl.MainWindow()
    window.show()
    window.raise_()
    QTimer.singleShot(0, lambda: (window.import_paths(files, module, **wanted), window.fit()))
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
