"""One disposable, preflighted pytest root per invocation (Potbot contract)."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import re
import tempfile

import pytest

from danceflow_vibeflow.temporary import TemporaryDirectory, create_directory

_FACTORY = pytest.StashKey()


class WorkspaceTempFactory:
    def __init__(self, root: Path):
        self.root = root

    def getbasetemp(self):
        return self.root

    def mktemp(self, basename, numbered=True):
        if (not isinstance(basename, str) or not re.fullmatch(r"[A-Za-z0-9._-]{1,48}", basename)
                or basename in {".", ".."}):
            raise ValueError("Temporary basename must be a bounded relative component")
        if numbered:
            # The session owns the enclosing tree and removes every child.
            return Path(TemporaryDirectory(prefix=basename + "-", dir=self.root).name)
        path = self.root / basename
        path.mkdir(mode=0o777 if os.name == "nt" else 0o700)
        return path


@pytest.hookimpl(tryfirst=True)
def pytest_configure(config):
    supplied = config.option.basetemp
    configured = os.environ.get("VIBEFLOW_TEMP_ROOT")
    checkout = Path(__file__).parent.resolve()
    key = hashlib.sha256(str(checkout).casefold().encode("utf-8")).hexdigest()[:12]
    parent = (Path(supplied).absolute() if supplied else Path(configured).absolute() if configured else
              Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "VibeFlow" / "pytest-tmp"
              if os.name == "nt" else Path("/tmp").resolve() if os.environ.get("GITHUB_ACTIONS") == "true"
              else checkout / ".test-tmp")
    prefix = f"vf-pytest-{key}-" if os.name == "nt" else "vf-pytest-"
    owner = TemporaryDirectory(prefix=prefix, dir=parent)
    # Register cleanup immediately, including partial configuration failures.
    config.add_cleanup(owner.cleanup)
    root = Path(owner.name)
    base = create_directory(root / "run")
    process = create_directory(root / "process")
    cache = create_directory(root / "cache" / "v" / "cache").parents[1]
    config.stash[_FACTORY] = WorkspaceTempFactory(base)
    config.option.basetemp = str(base)
    config._inicache["cache_dir"] = str(cache)
    previous = {key: os.environ.get(key) for key in ("TEMP", "TMP", "TMPDIR", "VIBEFLOW_TEMP_ROOT")}
    old_tempdir = tempfile.tempdir
    def restore():
        tempfile.tempdir = old_tempdir
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
    config.add_cleanup(restore)
    for key in previous:
        os.environ[key] = str(process)
    tempfile.tempdir = str(process)


@pytest.fixture(scope="session")
def tmp_path_factory(request):
    return request.config.stash[_FACTORY]


@pytest.fixture
def tmp_path(tmp_path_factory, request):
    name = re.sub(r"[^A-Za-z0-9._-]", "_", request.node.name)[:12] or "test"
    return tmp_path_factory.mktemp(name)


@pytest.fixture(autouse=True)
def no_real_tray_autostart(monkeypatch):
    monkeypatch.setenv("VIBEFLOW_AUTOSTART", "0")
    monkeypatch.setenv("RASTERMOVES_TRAY_AUTOSTART", "0")
