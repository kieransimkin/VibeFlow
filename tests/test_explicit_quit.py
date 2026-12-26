"""Explicit Quit must work even when the history window normally hides on close."""
import os
from pathlib import Path
import subprocess
import sys

import pytest


@pytest.mark.parametrize("control", ["button", "menu"])
def test_explicit_quit_with_history_visible(tmp_path, control):
    pytest.importorskip("PySide6")
    from danceflow_vibeflow import moves_tray
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
    env["PYTHONPATH"] = str(Path(moves_tray.__file__).resolve().parents[1]) + os.pathsep + env.get("PYTHONPATH", "")
    script = """
from pathlib import Path
import sys
from types import SimpleNamespace
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QPushButton, QSystemTrayIcon
from danceflow_vibeflow import moves_tree_ui, moves_tray

QSystemTrayIcon.isSystemTrayAvailable = staticmethod(lambda: True)
moves_tray.Receiver.start = lambda self: None
original = moves_tree_ui.make_window
events = []

def capture(owner):
    window = original(owner)
    def check():
        assert owner.window.isVisible()
        owner.window.close()
        assert not owner.window.isVisible()
        owner.show_history()
        assert owner.window.isVisible()
        window.show()
        assert window.isVisible()
        events.append("reopened")
        if sys.argv[2] == "button":
            next(b for b in owner.window.findChildren(QPushButton) if b.text() == "Quit tray").click()
        else:
            next(a for a in owner.menu.actions() if a.text() == "Quit VibeFlow").trigger()
    owner.app.aboutToQuit.connect(lambda: events.append("cleanup"))
    QTimer.singleShot(100, check)
    QTimer.singleShot(3000, lambda: QApplication.exit(5))
    return window

moves_tree_ui.make_window = capture
path = Path(sys.argv[1])
code = moves_tray.run_gui(SimpleNamespace(history_dir=path, show_history=True,
                                         no_popups=True, smoke_test=False))
print("Quit status", code, events, "lock released", not (path / "tray.lock").exists(), flush=True)
assert events == ["reopened", "cleanup"] and not (path / "tray.lock").exists()
raise SystemExit(code)
"""
    subprocess.run([sys.executable, "-c", script, str(tmp_path / "archive"), control],
                   env=env, timeout=20, check=True)
