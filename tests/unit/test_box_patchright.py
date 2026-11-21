"""The six Patchright driver fixes still apply to the pinned Patchright."""

from __future__ import annotations

from importlib import metadata
from pathlib import Path

import pytest

from stealthbox.box import patchright_fixes

PYPROJECT = Path(__file__).resolve().parents[2] / "pyproject.toml"


def test_patchright_is_pinned_to_the_version_the_fixes_are_for():
    assert '"patchright==1.63.0"' in PYPROJECT.read_text()
    assert metadata.version("patchright") == "1.63.0"


def test_every_fix_applies_cleanly_to_the_pinned_driver(tmp_path):
    bundle = tmp_path / "coreBundle.js"
    source = patchright_fixes.BUNDLE.read_text()
    unpatched = source
    for old, new, count in patchright_fixes.PATCHES:
        unpatched = unpatched.replace(new, old) if patchright_fixes._applied(source, old, new, count) else unpatched
    bundle.write_text(unpatched)
    assert patchright_fixes.patch(bundle) == len(patchright_fixes.PATCHES) == 6
    assert patchright_fixes.is_patched(bundle)
    assert patchright_fixes.patch(bundle) == 0, "applying again changes nothing"


def test_each_fix_removes_what_a_page_could_notice(tmp_path):
    patched, _ = patchright_fixes.patched(patchright_fixes.BUNDLE.read_text())
    assert 'send("Emulation.setFocusEmulationEnabled", { enabled: true })' not in patched
    assert "if (!skipDefaultOverrides) promises2.push(this._updateEmulateMedia());" not in patched
    assert '{ type: "service_worker", exclude: true }' in patched
    assert "setRequestInterception(this._page.needsRequestInterception())" in patched
    assert "chmod(artifactsDir, 0o1733)" in patched


def test_a_changed_driver_is_refused(tmp_path):
    with pytest.raises(patchright_fixes.PatchrightChanged):
        patchright_fixes.patched("// a driver none of the fixes recognise")
