"""Check discovery without using real user profiles or starting a desktop."""
import os
from pathlib import Path

import pytest

from danceflow_vibeflow import moves, moves_supervisor
from danceflow_vibeflow.temporary import TemporaryDirectory


@pytest.mark.skipif(os.name != "nt", reason="Windows profile folder")
def test_account_registry_ignores_job_temp(tmp_path, monkeypatch):
    import platformdirs

    def profile(appname=None, appauthor=False):
        return str(tmp_path / (appname or ""))

    monkeypatch.setattr(platformdirs, "user_data_dir", profile)
    (tmp_path / "Temp").mkdir()
    directory = tmp_path / "Temp" / "DanceFlow-IPC"
    services = []
    try:
        for name in ("FrameRudiments", "RasterMoves", "PixelCue", "Potbot"):
            for var in ("TMP", "TEMP", "TMPDIR"):
                monkeypatch.setenv(var, str(tmp_path / name))
            svc = moves.MovesService(producer=name)
            assert svc.directory == directory
            services.append(svc)
            svc.start()
        assert {r["instance_id"] for r in moves.discover()} == {s.instance_id for s in services}
        assert moves_supervisor.Registry().directory == tmp_path / "RasterMoves" / "ipc"
    finally:
        for svc in services:
            svc.close()
    assert not list(directory.iterdir())


@pytest.fixture
def short_root(tmp_path):
    if os.name == "nt":
        yield tmp_path
    else:
        with TemporaryDirectory(prefix="vf-", dir=Path("/tmp").resolve()) as root:
            yield Path(root)


def test_default_reader_includes_old_producers_and_explicit_roots_stay_isolated(short_root, monkeypatch):
    old, new = short_root / "old", short_root / "new"
    monkeypatch.setattr(moves, "registry_dir", lambda: new)
    monkeypatch.setattr(moves, "election_dir", lambda: old)
    services = [moves.MovesService(producer="FrameRudiments"), moves.MovesService(old)]
    try:
        for svc in services:
            svc.start()
        assert {r["instance_id"] for r in moves.discover()} == {s.instance_id for s in services}
        assert [r["instance_id"] for r in moves.discover(new)] == [services[0].instance_id]
        assert [r["instance_id"] for r in moves.discover(old)] == [services[1].instance_id]
        original = moves._discover_in

        def restricted(path):
            if path == old:
                raise PermissionError
            return original(path)

        monkeypatch.setattr(moves, "_discover_in", restricted)
        assert [r["instance_id"] for r in moves.discover()] == [services[0].instance_id]
    finally:
        for svc in services:
            svc.close()


def test_same_registry_scanned_once(tmp_path, monkeypatch):
    observed = []
    monkeypatch.setattr(moves, "registry_dir", lambda: tmp_path)
    monkeypatch.setattr(moves, "election_dir", lambda: tmp_path)
    monkeypatch.setattr(moves, "_discover_in", lambda path: observed.append(path) or [])
    assert moves.discover() == []
    assert observed == [tmp_path]
