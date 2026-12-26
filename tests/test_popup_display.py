"""Exercise the actual Qt tray with a synthetic archive and simulated monitor state."""
from pathlib import Path
import os
import subprocess
import sys
from types import SimpleNamespace

import pytest

from danceflow_vibeflow import popup_display


def test_work_area_with_negative_origin_and_pointer_on_second_screen():
    pytest.importorskip("PySide6")
    from PySide6.QtCore import QPoint, QRect, QSize

    left, right = QRect(-1600, -120, 1600, 900), QRect(0, 0, 1920, 1040)
    tray = QRect(1780, 1010, 16, 16)
    app = SimpleNamespace(screenAt=lambda point: next(
        (area for area in (left, right) if area.contains(point)), None),
        primaryScreen=lambda: right)
    assert popup_display.target_screen(app, QPoint(-30, 45), tray) == left
    assert popup_display.target_screen(app, QPoint(0, -40), tray) == right
    assert popup_display.target_screen(app, QPoint(0, -40), QRect()) == right
    size = QSize(346, 375)
    assert popup_display.corner(left, size) == (-358, 393)
    assert popup_display.corner(left, size, upper=True) == (-358, -108)
    assert popup_display.corner(QRect(8, 9, 348, 376), size) == (8, 9)


def test_recall_reposition_paired_asset_and_mute(tmp_path):
    pytest.importorskip("PySide6")
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
    env["PYTHONPATH"] = str(Path(popup_display.__file__).resolve().parents[1]) + os.pathsep + env.get("PYTHONPATH", "")
    script = r"""
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
import sys, time, traceback
from PIL import Image
from PySide6 import QtCore
from PySide6.QtCore import QTimer, QSettings, Qt
from PySide6.QtWidgets import QApplication, QSystemTrayIcon
from danceflow_vibeflow import moves_tree_ui, moves_tray, popup_display

base = Path(sys.argv[1])
settings = QSettings(str(base / "settings.ini"), QSettings.Format.IniFormat)
settings.setValue("popupMode", "final")
QtCore.QSettings = lambda *_: settings
QSystemTrayIcon.isSystemTrayAvailable = staticmethod(lambda: True)
moves_tray.Receiver.start = lambda self: None
popup_display.windows_desktop = lambda _: True
observations = iter(["hidden", "exposed", "covered", "covered"])
popup_display.exposure = lambda _: next(observations)
history = moves_tray.History(base / "archive")
data = BytesIO()
Image.new("RGB", (32, 24), "blue").save(data, "PNG")
record = dict(pid=42, instance_id="a"*32, token="synthetic")
for n, stage in enumerate(("final", "tile"), 1):
    metadata = dict(schema=1, encoding="png", instance_id=record["instance_id"], pid=42,
                    sequence=n, timestamp_ns=time.time_ns(), width=32, height=24, canvas=[32,24],
                    rect=[0,0,32,24], job_id="b"*32, operation="upscale", stage=stage, mode="RGB")
    history.put(record, metadata, data.getvalue())
before = history.stats()
original = moves_tree_ui.make_window
events = []

def capture(owner):
    window = original(owner)

    def check():
        try:
            p = owner.popup
            if not p.isVisible() or "visible" not in owner.preview_status.text():
                return QTimer.singleShot(30, check)
            assert p.relocated and p.frame_id == 1 and not p.preview.pixmap().isNull()
            assert p.timer.interval() == 15000 and p.timer.isActive()
            assert p.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
            assert p.heading.text().endswith("SAVED BITMAP")
            assert p.y() < p.screen().availableGeometry().center().y()
            assert owner.cursor == 2 and not owner.pending
            # A file arriving after a bitmap must leave the displayed target intact.
            p.present_file("example.mp4")
            assert p.view.isVisible() and p.files.isVisible() and p.frame_id == 1
            p.check.stop()
            p.check_display()
            assert p.relocated and p.check.isActive()
            p.check.stop()
            p.check_display()
            assert not p.check.isActive() and owner.preview_status.text().endswith("covered")
            # No file decoding. File-first delivery uses the same two controls.
            p.dismiss()
            assert not p.isVisible() and not p.timer.isActive() and not p.file_timer.isActive()
            p.present_file("example.mp4")
            assert not p.view.isVisible() and p.files.isVisible() and p.frame_id is None
            p.present(history.get(1), 0, QtGui.QPixmap())
            assert p.files.isVisible() and p.view.isVisible()
            p.files.click()
            assert owner.asset_window.isVisible() and not p.isVisible()
            owner.recall_action.trigger()
            assert owner.recall is not None
            owner.set_mode("paused")
            assert owner.recall is None and not owner.recall_action.isEnabled()
            owner.recall_latest()
            assert owner.recall is None and not p.isVisible() and not p.check.isActive()
            assert before == history.stats()
            events.append("ok")
            owner.quit_tray()
        except BaseException:
            traceback.print_exc()
            QApplication.exit(2)

    QTimer.singleShot(30, check)
    QTimer.singleShot(7000, lambda: QApplication.exit(3))
    return window

from PySide6 import QtGui
moves_tree_ui.make_window = capture
code = moves_tray.run_gui(SimpleNamespace(history_dir=history.root, show_history=False,
    no_popups=False, smoke_test=False, preview_latest=True))
assert events == ["ok"]
raise SystemExit(code)
"""
    subprocess.run([sys.executable, "-c", script, str(tmp_path)], env=env, timeout=22, check=True)
