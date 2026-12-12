"""Design-doc rule: the analytics package is non-identifying. It must never import a face model or library,
nor this project's face-recognition modules. The face feature lives elsewhere in app/ and stays separate."""
import ast
import subprocess
import sys
from pathlib import Path

PKG = Path(__file__).resolve().parents[2] / "app" / "analytics"
FORBIDDEN = ("insightface", "face_recognition", "dlib", "deepface", "facenet", "retinaface", "arcface", "mtcnn",
             "app.engine", "app.matcher", "app.enroll", "app.pipeline", "app.search", "app.notify")


def imported_names(path: Path) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
            names |= {f"{node.module}.{a.name}" for a in node.names}
    return names


def test_no_module_in_the_analytics_package_imports_a_face_library():
    bad = {}
    for py in PKG.glob("*.py"):
        hits = sorted(n for n in imported_names(py) if any(n == f or n.startswith(f + ".") for f in FORBIDDEN))
        if hits:
            bad[py.name] = hits
    assert not bad, f"face-related imports are not allowed in app/analytics: {bad}"


def test_importing_the_whole_package_does_not_load_a_face_model():
    mods = sorted(p.stem for p in PKG.glob("*.py") if p.stem != "__init__")
    code = ("import sys, importlib\n"
            + "".join(f"importlib.import_module('app.analytics.{m}')\n" for m in mods)
            + f"bad = [m for m in sys.modules if m.split('.')[0] in {FORBIDDEN[:8]!r} or m in {FORBIDDEN[8:]!r}]\n"
            + "print('LOADED:' + ','.join(bad))\n")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=PKG.parents[1])
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip().endswith("LOADED:"), out.stdout
