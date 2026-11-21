import json
import os
import subprocess
import sys
import uuid
from dataclasses import dataclass

import pytest

from stealthbox import client
from tests.support.fake_api import TOKEN, FakeApi


@dataclass
class Run:
    code: int
    out: str
    err: str

    @property
    def json(self) -> dict:
        """The whole of stdout, strictly: exactly one JSON object and nothing else."""
        assert self.out.endswith("\n") and self.out.count("\n") == 1, f"stdout is not one line: {self.out!r}"
        value = json.loads(self.out)
        assert isinstance(value, dict)
        return value


@pytest.fixture
def api():
    fake = FakeApi().start()
    yield fake
    fake.stop()


@pytest.fixture
def data(tmp_path):
    (tmp_path / "api-token").write_text(TOKEN + "\n")
    return tmp_path


@pytest.fixture
def environment(api, data):
    return {"STEALTHBOX_DATA": str(data), "STEALTHBOX_API_PORT": str(api.port)}


@pytest.fixture
def run(environment, capsys):
    """The client run in this process: faster, and `monkeypatch` reaches it."""
    def invoke(*arguments: str, environ: dict | None = None) -> Run:
        code = client.main(list(arguments), environ if environ is not None else environment)
        captured = capsys.readouterr()
        return Run(code, captured.out, captured.err)
    return invoke


@pytest.fixture
def run_process(environment):
    """The client as a real subprocess: what a bot's shell runs."""
    def invoke(*arguments: str, environ: dict | None = None) -> Run:
        process = subprocess.run([sys.executable, "-m", "stealthbox.cli", *arguments], capture_output=True,
                                 text=True, timeout=60, env={**os.environ, **(environ or environment)})
        return Run(process.returncode, process.stdout, process.stderr)
    return invoke


@pytest.fixture
def fixed_ids(monkeypatch):
    """uuid4 gives 00000000-0000-4000-8000-000000000001, ...2, and so on."""
    counter = iter(range(1, 1000))
    monkeypatch.setattr(uuid, "uuid4", lambda: uuid.UUID(int=next(counter) | (4 << 76) | (2 << 62), version=4))
