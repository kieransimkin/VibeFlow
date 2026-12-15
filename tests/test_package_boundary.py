"""Standalone release, launch selection and legacy protocol identity."""
from pathlib import Path
import os
import sys
import pytest

from danceflow_vibeflow import moves, moves_supervisor as supervisor
from danceflow_vibeflow import __version__


def test_standalone_import_does_not_load_rastermoves():
    import subprocess
    code = 'import sys; from danceflow_vibeflow import moves, moves_receiver, moves_supervisor; assert not any(n == "rastermoves" or n.startswith("rastermoves.") for n in sys.modules)'
    root = Path(moves.__file__).resolve().parents[1]
    subprocess.run([sys.executable, '-c', code], check=True,
                   env={**os.environ, 'PYTHONPATH': str(root) + os.pathsep + os.environ.get('PYTHONPATH', '')})


def test_launch_installed_package_not_unrelated_path(monkeypatch):
    for key in ('VIBEFLOW_EXECUTABLE', 'RASTERMOVES_TRAY_EXECUTABLE'):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(supervisor.importlib.util, 'find_spec', lambda name: object())
    monkeypatch.setattr(sys, 'frozen', False, raising=False)
    assert supervisor.launch_command()[1:] == ['-m', 'danceflow_vibeflow']


def test_frozen_renderer_entrypoint(monkeypatch):
    for key in ('VIBEFLOW_EXECUTABLE', 'RASTERMOVES_TRAY_EXECUTABLE', 'APPIMAGE'):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    assert supervisor.launch_command() == [sys.executable, '--vibeflow']


def test_legacy_executable_override(monkeypatch, tmp_path):
    executable = tmp_path / 'VibeFlow'
    executable.touch()
    monkeypatch.delenv('VIBEFLOW_EXECUTABLE', raising=False)
    monkeypatch.setenv('RASTERMOVES_TRAY_EXECUTABLE', str(executable))
    assert supervisor.launch_command() == [str(executable)]


def test_legacy_wire_names(tmp_path):
    assert moves.SCHEMA == 1 and moves.GROUP == 'moves'
    registry = supervisor.Registry(tmp_path)
    assert registry.pidfile.name == 'tray.pid'
    assert registry.lockfile.name == 'tray-start.lock'
    assert 'RasterMovesTray-' in supervisor.heartbeat_endpoint(12, tmp_path) if os.name == 'nt' else supervisor.heartbeat_endpoint(12, tmp_path).endswith('tray-12.sock')


@pytest.mark.parametrize("autostart_flag", ["VIBEFLOW_AUTOSTART", "RASTERMOVES_TRAY_AUTOSTART"])
def test_headless_disables_only_tray(monkeypatch, autostart_flag):
    for key in ("VIBEFLOW_MOVES", "RASTERMOVES_MOVES", "FRAMERUDIMENTS_ASSETS", autostart_flag):
        monkeypatch.setenv(key, "0")
    monkeypatch.setattr(moves, "_service", None)
    monkeypatch.setattr(moves, "_named_services", {})
    monkeypatch.setattr(moves, "_failed", False)
    monkeypatch.setattr(moves, "_named_failed", set())
    tray_launches = []
    monkeypatch.setattr(supervisor, "TrayMonitor", lambda *a: tray_launches.append(a))

    class Service:
        directory = object()

        def start(self):
            return self

    monkeypatch.setattr(moves, "MovesService", lambda **_: Service())
    for name in ("RasterMoves", "FrameRudiments", "PixelCue", "Potbot"):
        service = moves.ensure_service(producer=name)
        assert service is not None and service is moves.current_service(name)
    assert not tray_launches


def test_configured_python_isolated_from_producer(monkeypatch, tmp_path):
    executable = tmp_path / "desktop-python"
    executable.touch()
    monkeypatch.delenv("VIBEFLOW_EXECUTABLE", raising=False)
    monkeypatch.delenv("RASTERMOVES_TRAY_EXECUTABLE", raising=False)
    monkeypatch.setenv("VIBEFLOW_PYTHON", str(executable))
    monkeypatch.setattr(supervisor.importlib.util, "find_spec", lambda name: None)
    assert supervisor.launch_command() == [
        str(executable), "-I", "-m", "danceflow_vibeflow"
    ]


def test_missing_socket_dependency_is_actionable(monkeypatch):
    for key in ("VIBEFLOW_EXECUTABLE", "RASTERMOVES_TRAY_EXECUTABLE", "VIBEFLOW_PYTHON"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(sys, "frozen", False, raising=False)
    monkeypatch.setattr(supervisor.importlib.util, "find_spec",
                        lambda name: None if name == "aiohttp" else object())
    with pytest.raises(OSError, match="aiohttp.*VIBEFLOW_PYTHON"):
        supervisor.launch_command()


def test_runtime_checker_fails_before_tray_start_when_aiohttp_missing(monkeypatch, capsys):
    import builtins
    from danceflow_vibeflow import moves_tray

    actual_import = builtins.__import__

    def without_aiohttp(name, *args, **kwargs):
        if name == "aiohttp":
            raise ModuleNotFoundError(name="aiohttp")
        return actual_import(name, *args, **kwargs)

    pytest.importorskip("PySide6")
    monkeypatch.setattr(builtins, "__import__", without_aiohttp)
    with pytest.raises(SystemExit) as exc:
        moves_tray.main(["--check-runtime"])
    assert exc.value.code == 1
    assert "cannot load aiohttp" in capsys.readouterr().err
