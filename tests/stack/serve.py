"""The API as the whole-stack tests run it: `stealthbox.api.__main__.assemble`, the product's
own assembly, with the scripted model, the page's own screen and input, and the box the
test started. The environment is the product's (STEALTHBOX_*), plus:

    STACK_SITES          the local test sites' address, for the model's scripts
    STACK_STEP_SECONDS   how long a script's waiting step takes
    STACK_CHECK_SECONDS  how often the pool checks idle browsers and memory
    STACK_WATCHDOG_SECONDS   how long a browser call may hang, and how long after the watchdog it may stay stuck
    STACK_CONNECT_SECONDS    how long a help run's connect to a bot's browser may take

    python -m tests.stack.serve
"""

from __future__ import annotations

import dataclasses
import logging
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
# The closed bot-check module from its source, as tests/conftest.py imports it.
sys.path.insert(0, str(ROOT / "closed"))

from stealthbox.api.__main__ import assemble, serve  # noqa: E402
from stealthbox.config import Config  # noqa: E402
from stealthbox.data import Data  # noqa: E402
from tests.stack.model import StackModel  # noqa: E402
from tests.support.page_surface import PageSurface  # noqa: E402


def page_surfaces(box, config):
    return lambda key, display, page: PageSurface(page, time_scale=0.1, jump=True)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s api %(levelname)s %(name)s %(message)s",
                        datefmt="%H:%M:%S")
    config = dataclasses.replace(
        Config.from_environment(), pause_scale=0, load_seconds=10, download_start_seconds=0.3,
        pool_check_seconds=float(os.environ["STACK_CHECK_SECONDS"]), browser_check_seconds=0.5,
        browser_open_seconds=30, password_scrypt_n=2 ** 10,
        watchdog_seconds=float(os.environ["STACK_WATCHDOG_SECONDS"]),
        hung_call_grace_seconds=float(os.environ["STACK_WATCHDOG_SECONDS"]),
        connect_seconds=float(os.environ["STACK_CONNECT_SECONDS"]))
    model = StackModel(os.environ["STACK_SITES"], float(os.environ["STACK_STEP_SECONDS"]))
    serve(assemble(config, Data(config.data_dir), model=model, surfaces=page_surfaces, box_url=config.box_url), config)


if __name__ == "__main__":
    main()
