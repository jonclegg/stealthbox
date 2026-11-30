"""The seven Patchright driver fixes still apply to the pinned Patchright."""

from __future__ import annotations

import ast
import shutil
import subprocess
import sys
from importlib import metadata
from pathlib import Path

import pytest

from stealthbox.box import patchright_fixes

PYPROJECT = Path(__file__).resolve().parents[2] / "pyproject.toml"


def test_patchright_is_pinned_to_the_version_the_fixes_are_for():
    assert f'"patchright=={patchright_fixes.PATCHRIGHT_VERSION}"' in PYPROJECT.read_text()
    assert metadata.version("patchright") == patchright_fixes.PATCHRIGHT_VERSION


def test_every_fix_applies_cleanly_to_the_pinned_driver(tmp_path):
    bundle = tmp_path / "coreBundle.js"
    source = patchright_fixes.driver_bundle().read_text()
    unpatched = source
    for old, new, count in patchright_fixes.PATCHES:
        unpatched = unpatched.replace(new, old) if patchright_fixes._applied(source, old, new, count) else unpatched
    bundle.write_text(unpatched)
    assert patchright_fixes.patch(bundle) == len(patchright_fixes.PATCHES) == 7
    assert patchright_fixes.patched(bundle.read_text())[1] == 0
    assert patchright_fixes.patch(bundle) == 0, "applying again changes nothing"


def test_each_fix_removes_what_a_page_could_notice(tmp_path):
    patched, _ = patchright_fixes.patched(patchright_fixes.driver_bundle().read_text())
    assert 'send("Emulation.setFocusEmulationEnabled", { enabled: true })' not in patched
    assert "if (!skipDefaultOverrides) promises2.push(this._updateEmulateMedia());" not in patched
    assert '{ type: "service_worker", exclude: true }' in patched
    assert "setRequestInterception(this._page.needsRequestInterception())" in patched
    assert "chmod(artifactsDir, 0o1733)" in patched


def test_a_closed_connection_fails_every_sessions_calls_in_flight():
    patched, _ = patchright_fixes.patched(patchright_fixes.driver_bundle().read_text())
    start = patched.index("      _onClose(reason) {\n        this._closed = true;\n        this._transport.onmessage")
    on_close = patched[start:patched.index("\n      }\n", start)]
    assert "for (const session of [...this._sessions.values()])" in on_close
    assert "this.rootSession.dispose();" not in on_close


def test_a_changed_driver_is_refused(tmp_path):
    with pytest.raises(patchright_fixes.PatchrightChanged):
        patchright_fixes.patched("// a driver none of the fixes recognise")


def installed_patchright(folder: Path, version: str, bundle_text: str) -> Path:
    """A Patchright as pip leaves it, as far as the fixes look: the package, its driver
    bundle, and its version in the package's metadata."""
    package = folder / "patchright"
    (package / "driver" / "package" / "lib").mkdir(parents=True)
    (package / "__init__.py").write_text("raise ImportError('the fixes must not import Patchright')\n")
    bundle = package / "driver" / "package" / "lib" / "coreBundle.js"
    bundle.write_text(bundle_text)
    (folder / f"patchright-{version}.dist-info").mkdir()
    (folder / f"patchright-{version}.dist-info" / "METADATA").write_text(f"Name: patchright\nVersion: {version}\n")
    return bundle


def run_alone(folder: Path) -> subprocess.CompletedProcess:
    """The file copied on its own, as a bot runs it from the installed app with its own
    Python: nothing of Stealthbox beside it, and the folder holding it first on the path."""
    script = folder / "patchright_fixes.py"
    shutil.copy(Path(patchright_fixes.__file__), script)
    return subprocess.run([sys.executable, "-E", "-s", str(script)], capture_output=True, text=True, timeout=60,
                          cwd=folder)


def unpatched_driver() -> str:
    source = patchright_fixes.driver_bundle().read_text()
    for old, new, count in patchright_fixes.PATCHES:
        if patchright_fixes._applied(source, old, new, count):
            source = source.replace(new, old)
    return source


def test_the_fixes_run_as_a_file_with_any_python_that_has_patchright(tmp_path):
    bundle = installed_patchright(tmp_path, patchright_fixes.PATCHRIGHT_VERSION, unpatched_driver())
    finished = run_alone(tmp_path)
    assert finished.returncode == 0, finished.stderr
    assert "7 of 7 fixes applied" in finished.stdout and patchright_fixes.patched(bundle.read_text())[1] == 0
    again = run_alone(tmp_path)
    assert again.returncode == 0 and "0 of 7 fixes applied" in again.stdout


def test_the_fixes_refuse_another_patchright_version_and_change_nothing(tmp_path):
    bundle = installed_patchright(tmp_path, "1.64.0", unpatched_driver())
    finished = run_alone(tmp_path)
    assert finished.returncode == 1
    assert "these fixes are for Patchright 1.63.0 and this Python has 1.64.0" in finished.stderr
    assert bundle.read_text() == unpatched_driver()


def test_the_fixes_import_only_the_standard_library():
    tree = ast.parse(Path(patchright_fixes.__file__).read_text())
    imported = {alias.name.split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
    imported |= {node.module.split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
    assert imported and imported <= sys.stdlib_module_names, imported - sys.stdlib_module_names
