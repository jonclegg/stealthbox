"""What a page sees of the browser is the persona the box assembled, its clock and
language are its exit IP's, and no automation trace shows."""

from __future__ import annotations

import pytest

from box_support import box_get, in_page, main_status
from stealthbox.box.browsers import IMAGE_FONTS, RENDER_NODE
from stealthbox.box.persona import (
    CHROME_FULL_VERSION, GPU, Catalogue, Host, Request, assemble, languages_for,
)

pytestmark = pytest.mark.box


@pytest.fixture(scope="module")
def persona(box_config):
    """The persona the box hands the main browser, assembled again from what it reports."""
    status = main_status()
    request = Request(box_config.persona, status["seed"], box_config.display, status["timezone"], status["locale"],
                      None, proxied=status["egress"] == "proxy", udp_answered=box_config.udp_answer)
    return assemble(request, Host.detect(RENDER_NODE, IMAGE_FONTS), Catalogue.load())


def seen(page, expression):
    return in_page(page, expression)


def test_the_user_agent_and_client_hints_are_chrome_156(page, persona):
    major = CHROME_FULL_VERSION.split(".")[0]
    assert f"Chrome/{major}.0.0.0" in seen(page, "navigator.userAgent")
    hints = seen(page, "navigator.userAgentData.getHighEntropyValues(['fullVersionList', 'platform', 'formFactors'])")
    assert {"brand": "Google Chrome", "version": CHROME_FULL_VERSION} in hints["fullVersionList"]
    assert hints["formFactors"] == ["Desktop"]
    assert hints["platform"] == persona.config["clientHints"]["platform"]
    if "navigator" in persona.config and "userAgent" in persona.config["navigator"]:
        assert seen(page, "navigator.userAgent") == persona.config["navigator"]["userAgent"]


def test_the_screen_is_the_display_and_the_window_fills_the_available_area(page, persona, box_config):
    width, height = box_config.display
    screen = seen(page, "({width: screen.width, height: screen.height, dpr: devicePixelRatio, availWidth: screen.availWidth,"
                        " availHeight: screen.availHeight, availTop: screen.availTop, outerWidth, outerHeight,"
                        " innerWidth, screenX, screenY})")
    dpr = persona.desktop["devicePixelRatio"]
    assert (screen["width"] * dpr, screen["height"] * dpr) == (width, height) and screen["dpr"] == dpr
    assert (screen["availWidth"], screen["availHeight"], screen["availTop"]) == (
        persona.desktop["availWidth"], persona.desktop["availHeight"], persona.desktop["availTop"])
    # Maximized: no 4 px frame, the window exactly the available area.
    assert screen["outerWidth"] == screen["availWidth"] == screen["innerWidth"] + 0
    assert screen["outerHeight"] == screen["availHeight"] and screen["screenY"] == screen["availTop"]


def test_the_timezone_and_languages_are_the_exit_ips(page):
    status = main_status()
    egress = box_get("/egress")
    assert status["exit_ip"] == egress["exit_ips"][status["egress"]]
    assert seen(page, "Intl.DateTimeFormat().resolvedOptions().timeZone") == status["timezone"]
    assert seen(page, "navigator.languages") == languages_for(status["locale"])
    assert seen(page, "Intl.DateTimeFormat().resolvedOptions().locale") == status["locale"]


# A family is present when text set in it measures differently from a generic family's.
FONT_PRESENT = """(family) => {
    const context = document.createElement('canvas').getContext('2d');
    const text = 'mmmmmmmmmmlli1WQ@#';
    return ['monospace', 'serif', 'sans-serif'].some((base) => {
        context.font = `72px ${base}`;
        const width = context.measureText(text).width;
        context.font = `72px '${family}', ${base}`;
        return context.measureText(text).width !== width;
    });
}"""


def font_present(page, family):
    return in_page(page, FONT_PRESENT, family)


def test_the_image_fonts_are_hidden_and_the_personas_answer(page, box_config):
    if box_config.persona == "linux":
        assert font_present(page, "Ubuntu") and font_present(page, "Liberation Sans Narrow")
        assert not font_present(page, "Selawik"), "linux-fonts.conf rejects what Ubuntu does not have"
        return
    for family in ("Liberation Sans", "DejaVu Sans", "WenQuanYi Zen Hei", "Arimo", "Droid Sans Fallback"):
        assert not font_present(page, family), family
    assert font_present(page, "Segoe UI" if box_config.persona == "windows" else "Helvetica")


def test_webgl_names_the_personas_gpu(page, persona):
    renderer = seen(page, """(() => {
        const gl = document.createElement('canvas').getContext('webgl');
        const info = gl.getExtension('WEBGL_debug_renderer_info');
        return [gl.getParameter(info.UNMASKED_VENDOR_WEBGL), gl.getParameter(info.UNMASKED_RENDERER_WEBGL)];
    })()""")
    params = persona.config.get("gpu", {}).get("webglParams", {})
    if "UNMASKED_RENDERER_WEBGL" in params:
        assert renderer == [params["UNMASKED_VENDOR_WEBGL"], params["UNMASKED_RENDERER_WEBGL"]]
    elif persona.rendering != GPU:
        assert "Intel" in renderer[1], "the Linux persona's llvmpipe names itself an HD 520"


def test_no_automation_trace_shows(page):
    assert seen(page, "navigator.webdriver") is False
    assert seen(page, "Object.getOwnPropertyNames(window).filter((name) => /^cdc_|^\\$cdc|__playwright|__pw|"
                      "__webdriver|callPhantom|domAutomation/.test(name))") == []
    assert seen(page, "typeof window.chrome") == "object"
    assert seen(page, "document.hasFocus()") is True
    assert seen(page, "document.visibilityState") == "visible"
    assert seen(page, "navigator.permissions.query({name: 'notifications'}).then((state) => state.state)") == "prompt"
    assert seen(page, "navigator.plugins.length") > 0


def test_media_devices_are_a_laptops(page):
    kinds = seen(page, "navigator.mediaDevices.enumerateDevices().then((devices) => devices.map((d) => d.kind).sort())")
    assert kinds == ["audioinput", "audiooutput", "videoinput"]
