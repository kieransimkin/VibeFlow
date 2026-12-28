"""VibeFlow Windows/macOS/Linux desktop monitor for local bitmap streams."""
from __future__ import annotations

import argparse
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import logging
import json
import os
import time
import sqlite3
from pathlib import Path
import sys

from . import __version__
from .moves_receiver import Frame, History, Receiver, history_directory
from .moves_composite import Tree, compose, group_key
from .asset_ui import describe_asset, make_asset_window
from .cues import decode_face_embedding, decode_face_preview
from .pondle_ui import describe_pondle, make_pondle_window
from .potbot_approvals import ApprovalPoller, REVIEW_URL


def describe(frame: Frame) -> str:
    m = frame.metadata
    stage = m["stage"].capitalize()
    if "tile_index" in m and "tile_count" in m:
        stage += f" {m['tile_index']}/{m['tile_count']}"
    title = m.get("workflow", {}).get("title")
    return (f"{title} Â· " if title else "") + f"{stage} Â· {m['width']} Ã— {m['height']} Â· {m.get('producer', 'RasterMoves')} PID {m['pid']}"


def details(frame: Frame) -> str:
    m = frame.metadata
    when = datetime.fromtimestamp(frame.received_ns / 1e9).strftime("%d %b %Y %H:%M:%S")
    operation = m.get("phase", m["operation"])
    model = m.get("model_id", "")
    x, y, w, h = m["rect"]
    cw, ch = m["canvas"]
    return (f"{when} Â· #{m['sequence']} Â· {operation}" + (f" Â· {model}" if model else "") +
            f"\nPosition: {x}, {y} Â· {w} Ã— {h} on {cw} Ã— {ch}" +
            (f" Â· attempt {m['attempt']}" if "attempt" in m else ""))


# Keep PySide6 out of CLI/model imports and allow --help without the tray extra.
def run_gui(args, owner=None):
    from PySide6.QtCore import Qt, QSize, QTimer, QSettings, QLockFile, QUrl
    from PySide6.QtGui import QAction, QIcon, QPixmap, QImage, QImageReader, QDesktopServices, QPainter, QColor
    from PySide6.QtWidgets import (QApplication, QSystemTrayIcon, QWidget, QVBoxLayout, QHBoxLayout,
                                  QLabel, QPushButton, QListWidget, QListWidgetItem, QMenu, QCheckBox,
                                  QSplitter, QMessageBox, QAbstractItemView, QSizePolicy, QComboBox, QPlainTextEdit)

    from .progress_ui import ProgressNotifications
    from .progress import progress_key

    def text_label(text=""):
        label = QLabel(text)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        return label

    def cue_face_pixmap(event):
        try:
            data = decode_face_preview(event["details"]["face_preview"])
            pix = QPixmap()
            if pix.loadFromData(data, "JPEG"):
                return pix
        except (KeyError, TypeError, ValueError):
            pass
        return QPixmap()

    def read_preview(path: Path, bounds: QSize):
        reader = QImageReader(str(path), b"png")
        size = reader.size()
        if size.isValid() and (size.width() > bounds.width() or size.height() > bounds.height()):
            reader.setScaledSize(size.scaled(bounds, Qt.AspectRatioMode.KeepAspectRatio))
        return reader.read()

    class PreviewLoader:
        """One decode worker; at most one pending preview per UI surface."""
        def __init__(self):
            self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="moves-preview")
            self.pending = {}
            self.generation = {}
            self.active = None
            self.timer = QTimer()
            self.timer.timeout.connect(self.poll)
            self.timer.start(50)

        def request(self, key, path, bounds, callback, *, renderer=read_preview):
            generation = self.generation.get(key, 0) + 1
            self.generation[key] = generation
            self.pending[key] = (generation, path, QSize(bounds), callback, renderer)
            self.poll()

        def cancel(self, key):
            self.generation[key] = self.generation.get(key, 0) + 1
            self.pending.pop(key, None)

        def busy(self, key):
            return key in self.pending or (self.active is not None and self.active[0] == key
                                           and self.active[1] == self.generation.get(key))

        def poll(self):
            if self.active is not None:
                key, generation, callback, future = self.active
                if not future.done():
                    return
                self.active = None
                if self.generation.get(key) == generation:
                    try:
                        image = future.result()
                        pix = QPixmap.fromImage(image) if not image.isNull() else QPixmap()
                    except Exception:
                        pix = QPixmap()
                    callback(pix)
            if self.pending:
                # A popup should not wait behind repeated history-window resizes.
                key = "popup" if "popup" in self.pending else next(iter(self.pending))
                generation, path, bounds, callback, renderer = self.pending.pop(key)
                self.active = (key, generation, callback, self.executor.submit(renderer, path, bounds))

        def close(self):
            self.timer.stop()
            self.pending.clear()
            self.executor.shutdown(wait=False, cancel_futures=True)

    from . import popup_display
    from .tray_icon import TrayDance, make_icons
    from PySide6.QtGui import QCursor
    dance_icons = []

    def tray_icon():
        if not dance_icons:
            dance_icons.extend(make_icons())
        return dance_icons[0]

    class Popup(QWidget):
        def __init__(self, owner):
            # Show without taking focus, but allow deliberate clicks to activate
            # this tool window so Windows can foreground the workflow window.
            super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint |
                             Qt.WindowType.WindowStaysOnTopHint)
            self.owner = owner
            self.frame = None
            self.frame_id = None
            self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
            self.setObjectName("movesPopup")
            self.setStyleSheet("""
                QWidget#movesPopup { background: #182431; border: 1px solid #53687d; border-radius: 12px; }
                QLabel { color: #f2f6fc; background: transparent; }
                QPushButton { color: #f2f6fc; background: #30455a; border: 0; padding: 7px; border-radius: 6px; }
                QPushButton:hover { background: #42627e; }
            """)
            self.setFixedWidth(346)
            layout = QVBoxLayout(self)
            layout.setContentsMargins(13, 12, 13, 12)
            top = QHBoxLayout()
            name = text_label("VIBEFLOW  Â·  LIVE BITMAP")
            name.setStyleSheet("font-weight: bold; color: #9fd9ee; font-size: 11px;")
            self.heading = name
            top.addWidget(name, 1)
            close = QPushButton("Ã—")
            close.setFixedWidth(28)
            close.clicked.connect(self.dismiss)
            top.addWidget(close)
            layout.addLayout(top)
            self.preview = QLabel()
            self.preview.setFixedSize(318, 180)
            self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.preview.setTextFormat(Qt.TextFormat.PlainText)
            layout.addWidget(self.preview)
            self.title = text_label()
            self.title.setStyleSheet("font-weight: bold; font-size: 14px;")
            layout.addWidget(self.title)
            self.info = text_label()
            self.info.setStyleSheet("color: #bccddd; font-size: 11px;")
            layout.addWidget(self.info)
            self.file_label = text_label()
            self.file_label.setStyleSheet("color: #9fd9ee; font-size: 12px;")
            self.file_label.hide()
            layout.addWidget(self.file_label)
            self.files = QPushButton("Open generated assets")
            self.files.clicked.connect(self.open_files)
            self.files.hide()
            layout.addWidget(self.files)
            bottom = QHBoxLayout()
            view = self.view = QPushButton("View workflow")
            view.clicked.connect(self.open_current)
            bottom.addWidget(view, 1)
            pause = QPushButton("Pause popups")
            pause.clicked.connect(lambda: owner.set_mode("paused"))
            bottom.addWidget(pause, 1)
            layout.addLayout(bottom)
            self.timer = QTimer(self)
            self.timer.setSingleShot(True)
            self.timer.timeout.connect(self.expire_frame)
            self.file_timer = QTimer(self)
            self.file_timer.setSingleShot(True)
            self.file_timer.timeout.connect(self.expire_file)
            self.check = QTimer(self)
            self.check.setSingleShot(True)
            self.check.timeout.connect(self.check_display)
            self.windows = popup_display.windows_desktop(owner.app)
            self.relocated = False

        def show_frame(self, frame, backlog=0, *, recalled=False):
            def assembled(_path, bounds):
                # Rebuild from the archive, not the coalesced popup queue.
                # An authoritative final for this pass automatically wins.
                from io import BytesIO
                tree = Tree()
                key = group_key(frame)
                for candidate in self.owner.history.related_frames(frame):
                    if group_key(candidate) == key:
                        tree.add(candidate)
                node = tree.nodes.get(key[0])
                canvas = node.groups.get(key) if node else None
                if canvas is None:
                    return read_preview(frame.path, bounds)
                data = BytesIO()
                compose(canvas, (bounds.width(), bounds.height())).save(data, "PNG")
                return QImage.fromData(data.getvalue(), "PNG")

            self.owner.loader.request("popup", frame.path, self.preview.size(),
                                      lambda pix: self.present(frame, backlog, pix, recalled=recalled),
                                      renderer=assembled if (frame.metadata["stage"] == "tile" or
                                          frame.metadata.get("workflow_role") in {"output", "cached"}) else read_preview)

        def present(self, frame, backlog, pix, *, recalled=False):
            self.heading.setText("VIBEFLOW  Â·  SAVED BITMAP" if recalled else "VIBEFLOW  Â·  LIVE BITMAP")
            self.frame = frame
            self.frame_id = frame.id
            if pix.isNull():
                self.preview.setText("Preview unavailable â€” original saved")
            else:
                self.preview.setPixmap(pix)
            self.title.setText(describe(frame))
            suffix = f" Â· {backlog} more archived" if backlog else ""
            self.info.setText(f"#{frame.metadata['sequence']} Â· {frame.metadata.get('phase', frame.metadata['operation'])}" + suffix)
            self.timer.start(15000 if self.windows else 5000)
            self.display()

        def present_file(self, message):
            # Files and bitmaps arrive independently. Keep separate actions and
            # expiry times so neither channel can cover or displace the other.
            self.file_label.setText(self.file_label.fontMetrics().elidedText(
                "File Â· " + " ".join(message.split()), Qt.TextElideMode.ElideMiddle, 312))
            self.file_timer.start(15000)
            self.display()

        def display(self):
            bitmap = self.frame is not None
            attachment = self.file_timer.isActive()
            if not (bitmap or attachment):
                self.check.stop()
                self.hide()
                return
            if not bitmap:
                self.heading.setText("VIBEFLOW  Â·  GENERATED ASSETS")
            for child in (self.preview, self.title, self.info, self.view):
                child.setVisible(bitmap)
            self.file_label.setVisible(attachment)
            self.files.setVisible(attachment)
            self.layout().activate()
            self.adjustSize()
            if self.windows:
                self.relocated = False
                self.place()
                self.check.start(250)
                return
            tray_rect = self.owner.tray.geometry()
            screen = QApplication.screenAt(tray_rect.center()) if tray_rect.isValid() else None
            screen = screen or QApplication.primaryScreen()
            if screen is not None:
                area = screen.availableGeometry()
                upper = tray_rect.isValid() and tray_rect.center().y() < area.center().y()
                self.move(*popup_display.corner(area, self.size(), upper=upper))
            self.show()
            self.raise_()

        def place(self):
            screen = popup_display.target_screen(self.owner.app, QCursor.pos(), self.owner.tray.geometry())
            if screen is not None:
                if self.screen() != screen:
                    self.setScreen(screen)
                self.move(*popup_display.corner(screen.availableGeometry(), self.size(), upper=self.relocated))
            self.show()
            self.raise_()

        def check_display(self):
            if not self.isVisible():
                return
            result = popup_display.exposure(self)
            if result in ("hidden", "covered") and not self.relocated:
                self.relocated = True
                if result == "hidden":
                    # A reused HWND can be cloaked on a previous virtual desktop.
                    # Recreate just this tool, without activating another window.
                    self.hide()
                    self.destroy()
                self.place()
                self.check.start(400)
                return
            label = {"exposed": "visible", "hidden": "hidden", "covered": "covered",
                     "unknown": "visibility unknown"}[result]
            self.owner.preview_status.setText("Last popup check Â· " + label)

        def expire_frame(self):
            if self.windows and self.underMouse():
                self.timer.start(1000)
                return
            self.frame = self.frame_id = None
            self.preview.clear()
            self.display()

        def expire_file(self):
            if self.underMouse():
                self.file_timer.start(1000)
                return
            self.file_label.clear()
            self.display()

        def open_files(self):
            self.owner.asset_window.focus()
            self.dismiss()

        def dismiss(self):
            self.check.stop()
            self.file_timer.stop()
            self.file_label.clear()
            self.frame = self.frame_id = None
            self.preview.clear()
            self.owner.cancel_recall()
            self.owner.loader.cancel("popup")
            self.timer.stop()
            self.hide()

        def open_current(self):
            # Use the frame on screen, even if the archive is busy or a newer
            # preview is queued. Open the window before hiding the clicked tool.
            if self.frame is not None:
                self.owner.show_workflow(self.frame)
                self.dismiss()

    class FacePopup(QWidget):
        """Independent, non-focus-stealing face discovery preview."""
        def __init__(self, owner):
            super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint |
                             Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.WindowDoesNotAcceptFocus)
            self.owner = owner
            self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
            self.setObjectName("facePopup")
            self.setStyleSheet("QWidget#facePopup { background: #182431; border: 1px solid #53687d; border-radius: 12px; }"
                               "QLabel { color: #f2f6fc; background: transparent; }"
                               "QPushButton { color: #f2f6fc; background: #30455a; padding: 6px; border-radius: 6px; }")
            self.setFixedWidth(300)
            layout = QVBoxLayout(self)
            top = QHBoxLayout()
            top.addWidget(text_label("VIBEFLOW Â· FACE DISCOVERY"), 1)
            close = QPushButton("Ã—")
            close.clicked.connect(self.dismiss)
            top.addWidget(close)
            layout.addLayout(top)
            self.preview = QLabel()
            self.preview.setFixedSize(192, 192)
            self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
            layout.addWidget(self.preview, alignment=Qt.AlignmentFlag.AlignHCenter)
            self.title = text_label()
            layout.addWidget(self.title)
            self.subject = text_label()
            layout.addWidget(self.subject)
            button = QPushButton("View CUE discoveries")
            button.clicked.connect(self.open_history)
            layout.addWidget(button)
            self.timer = QTimer(self)
            self.timer.setSingleShot(True)
            self.timer.timeout.connect(self.dismiss)

        def present(self, event, pix, count=1):
            if pix.isNull():
                return
            self.preview.setPixmap(pix.scaled(self.preview.size(), Qt.AspectRatioMode.KeepAspectRatio,
                                              Qt.TransformationMode.SmoothTransformation))
            self.title.setText(event["summary"][:180] + (f" (+{count-1} more)" if count > 1 else ""))
            self.subject.setText(event["subject"][:100])
            self.adjustSize()
            tray_rect = self.owner.tray.geometry()
            screen = QApplication.screenAt(tray_rect.center()) if tray_rect.isValid() else None
            screen = screen or QApplication.primaryScreen()
            if screen is not None:
                area = screen.availableGeometry()
                # Reserve the usual bitmap popup's right-hand position.
                x = area.right() - self.width() - 370
                y = area.bottom() - self.height() - 12
                if tray_rect.isValid() and tray_rect.center().y() < area.center().y():
                    y = area.top() + 12
                self.move(max(area.left(), x), max(area.top(), y))
            self.show()
            self.raise_()
            self.timer.start(5000)

        def dismiss(self):
            self.timer.stop()
            self.hide()
            self.preview.clear()

        def open_history(self):
            self.dismiss()
            self.owner.show_cues()

    class ArchiveWindow(QWidget):
        PAGE_SIZE = 100

        def __init__(self, owner):
            super().__init__()
            self.owner = owner
            self.selected = None
            self.oldest = None
            self.frames = {}
            self.page_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="moves-history")
            self.page_active = self.page_pending = None
            self.page_timer = QTimer(self)
            self.page_timer.timeout.connect(self.poll_page)
            self.setWindowTitle("VibeFlow Â· Live bitmap history")
            self.resize(960, 640)
            layout = QVBoxLayout(self)
            self.status = text_label("Searching for live bitmap producersâ€¦")
            layout.addWidget(self.status)
            controls = QHBoxLayout()
            self.finals = QCheckBox("Final images only")
            self.finals.toggled.connect(lambda _: self.refresh())
            controls.addWidget(self.finals)
            self.follow = QCheckBox("Follow latest")
            self.follow.setChecked(True)
            controls.addWidget(self.follow)
            self.popup_mode = QComboBox()
            for mode, label in (("all", "All popups"), ("final", "Final popups"), ("paused", "Popups paused")):
                self.popup_mode.addItem(label, mode)
            self.popup_mode.setCurrentIndex(self.popup_mode.findData(owner.mode))
            self.popup_mode.currentIndexChanged.connect(lambda _: owner.set_mode(self.popup_mode.currentData()))
            controls.addWidget(self.popup_mode)
            controls.addStretch(1)
            latest = QPushButton("Latest")
            latest.clicked.connect(lambda: self.refresh())
            controls.addWidget(latest)
            assets = QPushButton("Generated assets")
            assets.clicked.connect(lambda: owner.asset_window.focus())
            controls.addWidget(assets)
            folder = QPushButton("Open archive folder")
            folder.clicked.connect(lambda: owner.open_path(owner.history.images))
            controls.addWidget(folder)
            quit_button = QPushButton("Quit tray")
            quit_button.clicked.connect(owner.quit_tray)
            controls.addWidget(quit_button)
            layout.addLayout(controls)
            splitter = QSplitter(Qt.Orientation.Horizontal)
            left = QWidget()
            left_layout = QVBoxLayout(left)
            left_layout.setContentsMargins(0, 0, 0, 0)
            self.list = QListWidget()
            self.list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
            self.list.currentItemChanged.connect(self.select_item)
            left_layout.addWidget(self.list, 1)
            self.older = QPushButton("Load older images")
            self.older.clicked.connect(self.load_older)
            left_layout.addWidget(self.older)
            splitter.addWidget(left)
            right = QWidget()
            right_layout = QVBoxLayout(right)
            self.preview = QLabel("Select an image to preview it")
            self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.preview.setMinimumSize(320, 240)
            self.preview.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
            self.preview.setTextFormat(Qt.TextFormat.PlainText)
            self.preview.setStyleSheet("background: #202832; color: #e9eef3;")
            right_layout.addWidget(self.preview, 1)
            self.info = text_label()
            right_layout.addWidget(self.info)
            actions = QHBoxLayout()
            self.original = QPushButton("Open original PNG")
            self.original.clicked.connect(lambda: owner.open_path(self.selected.path) if self.selected else None)
            self.original.setEnabled(False)
            actions.addWidget(self.original)
            reveal = QPushButton("Open image folder")
            reveal.clicked.connect(lambda: owner.open_path(self.selected.path.parent) if self.selected else None)
            actions.addWidget(reveal)
            right_layout.addLayout(actions)
            splitter.addWidget(right)
            splitter.setStretchFactor(0, 1)
            splitter.setStretchFactor(1, 2)
            layout.addWidget(splitter, 1)

        def closeEvent(self, event):
            if QSystemTrayIcon.isSystemTrayAvailable():
                event.ignore()
                self.hide()
            else:
                self.owner.quit_tray()
                event.accept()

        def resizeEvent(self, event):
            super().resizeEvent(event)
            # Avoid re-decoding the same large PNG on every pixel of window drag.
            if self.selected is not None and hasattr(self.owner, "resize_timer"):
                self.owner.resize_timer.start(180)

        def render_preview(self):
            if self.selected is None:
                return
            size = self.preview.size().boundedTo(QSize(1600, 1000))
            self.owner.loader.request("history", self.selected.path, size, self.present_preview)

        def present_preview(self, pix):
            if pix.isNull():
                self.preview.setText("Cannot decode preview. The original PNG remains archived.")
            else:
                self.preview.setPixmap(pix)

        def select_item(self, current, _previous):
            if current is None:
                return
            self.display(self.frames.get(current.data(Qt.ItemDataRole.UserRole)))

        def display(self, frame):
            if frame is None:
                return
            self.selected = frame
            self.preview.setText("Loading previewâ€¦")
            self.info.setText(describe(frame) + "\n" + details(frame))
            self.original.setEnabled(True)
            self.render_preview()

        def append_frames(self, frames):
            for frame in frames:
                self.frames[frame.id] = frame
                timestamp = datetime.fromtimestamp(frame.received_ns / 1e9).strftime("%H:%M:%S")
                item = QListWidgetItem(f"{timestamp}  #{frame.metadata['sequence']}\n{describe(frame)}")
                item.setData(Qt.ItemDataRole.UserRole, frame.id)
                self.list.addItem(item)
            if frames:
                self.oldest = frames[-1].id
            self.older.setEnabled(len(frames) == self.PAGE_SIZE)

        def request_page(self, frame_id=None, *, before=None):
            # Let the shell paint before constructing archive rows. Coalesce a
            # burst of requests while the sole database worker is busy.
            request = (frame_id, before, self.finals.isChecked())
            if self.page_active is None or request != self.page_active[0]:
                self.page_pending = request
            else:
                self.page_pending = None
            if not self.frames:
                self.preview.setText("Loading bitmap historyâ€¦")
            self.older.setEnabled(False)
            if not self.page_timer.isActive():
                self.page_timer.start(30)

        def read_page(self, request):
            frame_id, before, final_only = request
            history = self.owner.history
            frames = history.recent(before=before, limit=self.PAGE_SIZE, final_only=final_only)
            extra = history.get(frame_id) if frame_id is not None and all(f.id != frame_id for f in frames) else None
            return frames, extra

        def poll_page(self):
            if self.page_active is not None:
                request, future = self.page_active
                if not future.done():
                    return
                self.page_active = None
                if self.page_pending is None:
                    try:
                        frames, extra = future.result()
                    except (OSError, RuntimeError, ValueError, sqlite3.Error) as exc:
                        logging.warning("Bitmap history load failed (%s)", type(exc).__name__)
                        if not self.frames:
                            self.preview.setText("Cannot load bitmap history. Choose Latest to retry.")
                        self.older.setEnabled(self.oldest is not None)
                    else:
                        self.apply_page(request, frames, extra)
            if self.page_pending is not None:
                request, self.page_pending = self.page_pending, None
                self.page_active = (request, self.page_executor.submit(self.read_page, request))
            else:
                self.page_timer.stop()

        def refresh(self, frame_id=None):
            self.request_page(frame_id)

        def apply_page(self, request, frames, extra):
            frame_id, before, _final_only = request
            if before is not None:
                self.append_frames(frames)
                return
            previous = self.selected.id if self.selected and not self.follow.isChecked() else None
            self.list.blockSignals(True)
            try:
                self.list.clear()
                self.frames.clear()
                self.oldest = None
                self.append_frames(frames)
                wanted = frame_id if frame_id is not None else previous
                row = next((i for i in range(self.list.count())
                            if self.list.item(i).data(Qt.ItemDataRole.UserRole) == wanted), -1)
                if row < 0 and extra is not None:
                    # Notifications can refer to a row older than the current page.
                    self.frames[extra.id] = extra
                    item = QListWidgetItem(describe(extra))
                    item.setData(Qt.ItemDataRole.UserRole, extra.id)
                    self.list.insertItem(0, item)
                    row = 0
                if row < 0 and self.list.count():
                    row = 0
                self.list.setCurrentRow(row)
            finally:
                self.list.blockSignals(False)
            if row >= 0:
                self.select_item(self.list.item(row), None)
            else:
                self.selected = None
                self.owner.loader.cancel("history")
                self.preview.setText("No received bitmaps yet")
                self.info.clear()
                self.original.setEnabled(False)

        def load_older(self):
            if self.oldest is not None and not self.page_timer.isActive():
                self.follow.setChecked(False)
                self.request_page(before=self.oldest)

        def close_pages(self):
            self.page_timer.stop()
            self.page_executor.shutdown(wait=False, cancel_futures=True)

    class Controller:
        def __init__(self, app, history):
            self.app, self.history = app, history
            self.settings = QSettings("RasterMoves", "BitmapTray")
            self.mode = self.settings.value("popupMode", "all", type=str)
            if self.mode not in {"all", "final", "paused"}:
                self.mode = "all"
            stored_resume = self.settings.value("popupResumeMode", "all", type=str)
            self.resume_mode = (self.mode if self.mode != "paused" else
                                stored_resume if stored_resume in {"all", "final"} else "all")
            if args.no_popups:
                self.mode = "paused"
            self.pending = deque(maxlen=20)
            self.skipped = 0
            self.cursor = history.latest_id()  # no notification replay at startup
            self.window_cursor = self.cursor
            self.cue_cursor = history.latest_cue_id()
            self.pondle_cursor = history.latest_pondle_id()
            self.pondle_notifications = self.settings.value("pondleNotifications", True, type=bool)
            self.pondle_pending = None
            self.pondle_pending_count = 0
            self.pondle_last_popup = 0.0
            self.cue_window = QWidget()
            self.cue_window.setWindowTitle("VibeFlow Â· CUE discoveries")
            self.cue_window.resize(720, 480)
            cue_layout = QVBoxLayout(self.cue_window)
            self.cue_list = QListWidget()
            self.cue_list.setIconSize(QSize(64, 64))
            self.cue_preview = QLabel()
            self.cue_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.cue_preview.hide()
            self.cue_copy_embedding = QPushButton("Copy face embedding (JSON)")
            self.cue_copy_embedding.clicked.connect(self.copy_cue_embedding)
            self.cue_copy_embedding.setEnabled(False)
            self.cue_detail = QPlainTextEdit()
            self.cue_detail.setReadOnly(True)
            self.cue_detail.setMaximumBlockCount(500)
            cue_layout.addWidget(self.cue_list, 1)
            cue_layout.addWidget(self.cue_preview)
            cue_layout.addWidget(self.cue_detail, 1)
            cue_layout.addWidget(self.cue_copy_embedding)
            self.cue_list.currentItemChanged.connect(self.select_cue)
            older = QPushButton("Load older discoveries")
            older.clicked.connect(self.load_older_cues)
            cue_layout.addWidget(older)
            newest = QPushButton("Back to latest discoveries")
            newest.clicked.connect(self.show_cues)
            cue_layout.addWidget(newest)
            self.cue_notifications = self.settings.value("cueNotifications", True, type=bool)
            self.approval_notifications = self.settings.value("potbotApprovalNotifications", True, type=bool)
            self.approval_poller = ApprovalPoller()
            self.approval_popup = None
            self.cue_last_popup = 0.0
            self.cue_pending = None
            self.cue_pending_count = 0
            self.cue_follow = True
            self.asset_cursor = history.assets.latest_id()
            self.receiver = Receiver(history)
            self.loader = PreviewLoader()
            self.tray = QSystemTrayIcon(tray_icon(), app)
            self.dance = TrayDance(self.tray, app, dance_icons, enabled=self.settings.value("danceOnNotifications", True, type=bool))
            self.menu = QMenu()
            dance_toggle = self.menu.addAction("Dance on notifications (60 fps)")
            dance_toggle.setCheckable(True)
            dance_toggle.setChecked(self.dance.enabled)
            dance_toggle.toggled.connect(self.set_dance)
            self.status_action = self.menu.addAction("Looking for bitmap producersâ€¦")
            self.status_action.setEnabled(False)
            self.menu.addSeparator()
            self.menu.addAction("Open bitmap history", self.show_history)
            self.recall_action = self.menu.addAction("Show latest bitmap", self.recall_latest)
            self.recall_action.setEnabled(self.mode != "paused")
            self.preview_status = self.menu.addAction("No popup checked yet")
            self.preview_status.setEnabled(False)
            self.preview_status.setVisible(popup_display.windows_desktop(app))
            self.menu.addAction("Open CUE discoveries", self.show_cues)
            self.menu.addAction("Open progress notifications", lambda: self.progress_notifications.open())
            self.menu.addAction("Open Pondles", lambda: self.pondle_window.focus())
            self.menu.addAction("Review approvals in Potbot", self.open_potbot_approvals)
            self.menu.addAction("Open web approvals (fallback)", self.open_potbot_web_approvals)
            approval_toggle = self.menu.addAction("Potbot approval prompts")
            approval_toggle.setCheckable(True)
            approval_toggle.setChecked(self.approval_notifications)
            approval_toggle.toggled.connect(self.set_approval_notifications)
            pondle_toggle = self.menu.addAction("Pondle notifications")
            pondle_toggle.setCheckable(True)
            pondle_toggle.setChecked(self.pondle_notifications)
            pondle_toggle.toggled.connect(self.set_pondle_notifications)
            cue_toggle = self.menu.addAction("CUE notifications")
            cue_toggle.setCheckable(True)
            cue_toggle.setChecked(self.cue_notifications)
            cue_toggle.toggled.connect(self.set_cue_notifications)
            self.menu.addAction("Open generated assets", lambda: self.asset_window.focus())
            self.menu.addAction("Open workflow images", lambda: self.show_workflow())
            self.menu.addAction("Open archive folder", lambda: self.open_path(history.root))
            self.menu.addSeparator()
            self.mode_actions = {}
            for mode, label in (("all", "All asset and bitmap notifications"), ("final", "Final outputs only"),
                                ("paused", "Pause notifications (keep receiving)")):
                action = QAction(label, self.menu)
                action.setCheckable(True)
                action.setChecked(mode == self.mode)
                action.triggered.connect(lambda checked=False, value=mode: self.select_mode(value, checked))
                self.menu.addAction(action)
                self.mode_actions[mode] = action
            self.menu.addSeparator()
            self.menu.addAction("Quit VibeFlow", self.quit_tray)
            self.tray.setContextMenu(self.menu)
            self.tray.activated.connect(self.activate)
            self.tray.messageClicked.connect(self.notification_clicked)
            self.window = ArchiveWindow(self)
            self.asset_window = make_asset_window(self)
            self.pondle_window = make_pondle_window(self)
            self.last_notification = "bitmap"
            from .moves_tree_ui import make_window
            self.workflow_window = make_window(self)
            self.popup = Popup(self)
            self.face_popup = FacePopup(self)
            self.progress_notifications = ProgressNotifications(self.tray)
            self.progress_cursor, recent_progress = history.progress_snapshot(
                limit=self.progress_notifications.MAX_CARDS)
            for update in recent_progress:
                self.progress_notifications.apply(update)  # no popup replay at startup
            self.resize_timer = QTimer()
            self.resize_timer.setSingleShot(True)
            self.resize_timer.timeout.connect(self.window.render_preview)
            self.poll_timer = QTimer()
            self.poll_timer.timeout.connect(self.poll)
            self.show_timer = QTimer()
            self.show_timer.timeout.connect(self.show_next)
            self.error_count = 0
            self.tray.show()
            if not QSystemTrayIcon.isSystemTrayAvailable() or args.show_history:
                self.show_history()
            if not args.smoke_test:
                self.receiver.start()
            self.poll_timer.start(400)
            self.show_timer.start(750)
            self.recall = None
            self.recall_timer = QTimer(self.menu)
            self.recall_timer.timeout.connect(self.finish_recall)
            app.aboutToQuit.connect(self.close)
            if getattr(args, "preview_latest", False):
                QTimer.singleShot(0, self.recall_latest)

        def recall_latest(self):
            if self.mode == "paused" or self.recall is not None:
                return
            self.recall = self.window.page_executor.submit(
                self.history.recent, limit=1, final_only=self.mode == "final")
            self.recall_timer.start(50)

        def cancel_recall(self):
            self.recall_timer.stop()
            if self.recall is not None:
                self.recall.cancel()
                self.recall = None

        def finish_recall(self):
            if self.recall is None or not self.recall.done():
                return
            future = self.recall
            self.cancel_recall()
            try:
                frames = future.result()
            except (OSError, RuntimeError, ValueError, sqlite3.Error):
                self.window.status.setText("Cannot read the bitmap archive")
                self.show_history()
                return
            if frames:
                self.popup.show_frame(frames[0], recalled=True)
            else:
                self.show_history()

        def quit_tray(self, checked=False):
            # An explicit GUI-thread exit must bypass hide-on-close windows.
            # aboutToQuit still drains the receiver and releases the tray.
            self.app.exit(0)

        def open_potbot_approvals(self):
            from .potbot_approvals import request_native_review
            if getattr(self, "_approval_review_pending", False):
                return
            self._approval_review_pending = True

            def finished(ok):
                self._approval_review_pending = False
                if not ok:
                    self.tray.showMessage(
                        "Potbot desktop unavailable",
                        "Open the Potbot desktop and select Approvals, or choose the explicit web fallback.",
                        QSystemTrayIcon.MessageIcon.Information, 5000,
                    )

            request_native_review(self.app, finished)

        def open_potbot_web_approvals(self):
            # An explicit fallback only; ordinary review never opens a browser.
            QDesktopServices.openUrl(QUrl(REVIEW_URL))

        def set_approval_notifications(self, enabled):
            self.approval_notifications = enabled
            self.settings.setValue("potbotApprovalNotifications", enabled)
            if not enabled and self.approval_popup is not None:
                self.approval_popup.close()

        def prompt_potbot_approval(self, notice):
            # A native review request is not a decision. Prefer delivering it
            # immediately instead of relying on Windows toast click callbacks.
            from .potbot_approvals import request_native_review
            if getattr(self, "_approval_review_pending", False):
                return
            self._approval_review_pending = True

            def delivered(ok):
                self._approval_review_pending = False
                if not ok and self.approval_notifications:
                    self.prompt_potbot_approval_fallback(notice)

            request_native_review(self.app, delivered)

        def prompt_potbot_approval_fallback(self, notice):
            message = (f"{notice.count} pending Potbot approval(s): "
                       f"{notice.browsers} browser, {notice.tools} tested tool. "
                       "Review the exact scope in Potbot before approving or declining.")
            if self.approval_popup is not None and self.approval_popup.isVisible():
                self.approval_popup.setText(message)
                return
            dialog = QMessageBox()
            dialog.setWindowTitle("Potbot requires your approval")
            dialog.setTextFormat(Qt.TextFormat.PlainText)
            dialog.setText(message)
            dialog.setIcon(QMessageBox.Icon.Question)
            review = dialog.addButton("Review in Potbot", QMessageBox.ButtonRole.AcceptRole)
            later = dialog.addButton("Later", QMessageBox.ButtonRole.RejectRole)
            dialog.setDefaultButton(later)
            self.approval_popup = dialog
            def finished(_):
                if dialog.clickedButton() == review:
                    self.open_potbot_approvals()
                self.approval_popup = None
                dialog.deleteLater()
            dialog.finished.connect(finished)
            dialog.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
            dialog.open()
            dialog.raise_()
            dialog.activateWindow()
            self.last_notification = "potbot-approval"
            self.tray.showMessage("Potbot approval required", f"{notice.count} pending request(s). Click to review.",
                                  QSystemTrayIcon.MessageIcon.Information, 5000)

        def notification_clicked(self):
            if self.last_notification == "potbot-approval":
                self.open_potbot_approvals()
                return
            if self.last_notification == "asset":
                self.asset_window.focus()
            elif self.last_notification == "pondle":
                self.pondle_window.focus()
            elif self.last_notification == "cue":
                self.show_cues()
            else:
                self.show_history()

        def set_pondle_notifications(self, enabled):
            self.pondle_notifications = enabled
            self.settings.setValue("pondleNotifications", enabled)
            self.pondle_cursor = self.history.latest_pondle_id()
            self.pondle_pending = None
            self.pondle_pending_count = 0

        def set_cue_notifications(self, enabled):
            self.cue_notifications = enabled
            self.settings.setValue("cueNotifications", enabled)
            if not enabled:
                self.face_popup.dismiss()
                self.progress_notifications.dismiss()

        def append_cues(self, events):
            for event in events:
                item = QListWidgetItem(f"{event['producer']} Â· {event['kind']} Â· {event['subject']}")
                item.setData(Qt.ItemDataRole.UserRole, event)
                preview = cue_face_pixmap(event)
                if not preview.isNull():
                    item.setIcon(QIcon(preview))
                self.cue_list.addItem(item)

        def select_cue(self, item, _previous=None):
            self.cue_preview.clear()
            self.cue_preview.hide()
            self.cue_copy_embedding.setEnabled(False)
            if item is None:
                self.cue_detail.clear()
                return
            event = item.data(Qt.ItemDataRole.UserRole)
            preview = cue_face_pixmap(event)
            if not preview.isNull():
                self.cue_preview.setPixmap(preview.scaled(QSize(192, 192), Qt.AspectRatioMode.KeepAspectRatio,
                                                         Qt.TransformationMode.SmoothTransformation))
                self.cue_preview.show()
            details = dict(event['details'])
            # Binary fields are retained in SQLite, not dumped into the text widget.
            for key in ("face_preview", "face_embedding"):
                if isinstance(details.get(key), dict):
                    details[key] = {k: v for k, v in details[key].items() if k != "data"}
            self.cue_copy_embedding.setEnabled("face_embedding" in details)
            when = datetime.fromtimestamp(event['received_ns'] / 1e9).strftime("%d %b %Y %H:%M:%S")
            self.cue_detail.setPlainText(f"{when} Â· {event['evidence']} Â· {event['summary']}\n" +
                                    json.dumps(details, ensure_ascii=False, indent=2))

        def copy_cue_embedding(self):
            item = self.cue_list.currentItem()
            if item is None:
                return
            try:
                embedding = item.data(Qt.ItemDataRole.UserRole)["details"]["face_embedding"]
                vector = decode_face_embedding(embedding)
                QApplication.clipboard().setText(json.dumps({"model": embedding["model"],
                    "role": embedding["role"], "embedding": vector}, allow_nan=False))
            except (KeyError, TypeError, ValueError):
                return

        def refresh_cues(self):
            current = self.cue_list.currentItem()
            selected = current.data(Qt.ItemDataRole.UserRole)["id"] if current else None
            self.cue_list.clear()
            self.append_cues(self.history.recent_cues(limit=100))
            if self.cue_list.count():
                row = next((i for i in range(self.cue_list.count())
                            if self.cue_list.item(i).data(Qt.ItemDataRole.UserRole)["id"] == selected), 0)
                self.cue_list.setCurrentRow(row)

        def load_older_cues(self):
            count = self.cue_list.count()
            if not count:
                return
            last = self.cue_list.item(count - 1).data(Qt.ItemDataRole.UserRole)
            older = self.history.recent_cues(before=last['id'], limit=100)
            if older:
                self.cue_follow = False
                self.cue_list.clear()
                self.append_cues(older)
                self.cue_list.setCurrentRow(0)

        def show_cues(self, *_):
            self.cue_follow = True
            self.refresh_cues()
            self.cue_window.showNormal()
            self.cue_window.raise_()
            self.cue_window.activateWindow()

        def show_workflow(self, frame=None):
            self.workflow_window.focus_frame(frame)

        def open_path(self, path):
            if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
                QMessageBox.warning(self.window, "VibeFlow", f"Cannot open {path}")

        def set_dance(self, enabled):
            self.settings.setValue("danceOnNotifications", enabled)
            self.dance.set_enabled(enabled)

        def select_mode(self, mode, checked):
            if mode == "paused" and not checked:
                self.set_mode(self.resume_mode)
            elif mode == self.mode:
                # Current active mode is not a toggle. Re-check it without
                # clearing pending frames or advancing archive cursors.
                self.mode_actions[mode].setChecked(True)
            else:
                self.set_mode(mode)

        def set_mode(self, mode):
            if mode != "paused":
                self.resume_mode = mode
                self.settings.setValue("popupResumeMode", mode)
            self.mode = mode
            self.recall_action.setEnabled(mode != "paused")
            self.settings.setValue("popupMode", mode)
            for key, action in self.mode_actions.items():
                action.setChecked(key == mode)
            self.window.popup_mode.blockSignals(True)
            self.window.popup_mode.setCurrentIndex(self.window.popup_mode.findData(mode))
            self.window.popup_mode.blockSignals(False)
            self.pending.clear()
            self.skipped = 0
            self.cursor = self.history.latest_id()
            self.asset_cursor = self.history.assets.latest_id()
            self.pondle_cursor = self.history.latest_pondle_id()
            self.pondle_pending = None
            self.pondle_pending_count = 0
            self.popup.dismiss()
            if mode == "paused":
                self.dance.stop()
                self.face_popup.dismiss()
                self.progress_notifications.dismiss()

        def show_history(self, frame_id=None):
            # QAction.triggered supplies a bool; that is not a database ID.
            if type(frame_id) is bool:
                frame_id = None
            if frame_id is not None:
                self.window.follow.setChecked(False)
                self.window.finals.setChecked(False)
            self.window.showNormal()
            self.window.raise_()
            self.window.activateWindow()
            # A generic reopen must not discard a pending notification selection.
            if frame_id is not None or not self.window.page_timer.isActive():
                self.window.refresh(frame_id)

        def activate(self, reason):
            if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
                self.show_history()

        def poll(self):
            approval = self.approval_poller.poll(self.approval_notifications)
            if approval is not None:
                self.prompt_potbot_approval(approval)
            state = self.receiver.status()
            text = ("Connected PIDs: " + ", ".join(map(str, state.pids)) if state.pids else
                    "Waiting for VibeFlow producersâ€¦")
            if state.last_error:
                text += " Â· " + state.last_error
            self.status_action.setText(text)
            self.tray.setToolTip("VibeFlow\n" + text)
            self.window.status.setText(text + (f" Â· {self.skipped} popup previews coalesced" if self.skipped else ""))
            if state.error_count != self.error_count:
                self.error_count = state.error_count
                if self.tray.isVisible() and state.last_error:
                    self.last_notification = "bitmap"
                    self.tray.showMessage("VibeFlow", state.last_error, QSystemTrayIcon.MessageIcon.Warning, 5000)
            try:
                if self.mode == "paused":
                    self.cursor = self.history.latest_id()
                else:
                    self.cursor, frames, missed = self.history.since(self.cursor, limit=20,
                                                                     final_only=self.mode == "final")
                    self.skipped += missed
                    if frames:
                        self.cancel_recall()
                        self.dance.notify()
                    for frame in frames:
                        if len(self.pending) == self.pending.maxlen:
                            self.skipped += 1
                        self.pending.append(frame)
                latest = self.history.latest_id()
                if (self.window.isVisible() and self.window.follow.isChecked()
                        and not self.window.page_timer.isActive()
                        and latest != self.window_cursor):
                    self.window.refresh()
                    self.window_cursor = latest
                self.asset_window.poll()
                asset_latest = self.history.assets.latest_id()
                if asset_latest > self.asset_cursor:
                    candidates = [a for a in self.history.assets.recent(limit=20) if a.id > self.asset_cursor]
                    self.asset_cursor = asset_latest
                    if self.mode == "final":
                        candidates = [a for a in candidates if a.metadata["stage"] == "final"]
                    if self.mode != "paused" and candidates:
                        self.dance.notify()
                        # Archive all completed files; coalesce only presentation.
                        title = "VibeFlow Â· Generated asset" if len(candidates) == 1 else "VibeFlow Â· New generated assets"
                        message = describe_asset(candidates[0])
                        if len(candidates) > 1:
                            message += f" (+{len(candidates)-1} more)"
                        if self.popup.windows:
                            self.popup.present_file(message)
                        elif QSystemTrayIcon.isSystemTrayAvailable():
                            self.last_notification = "asset"
                            self.tray.showMessage(title, message, QSystemTrayIcon.MessageIcon.Information, 5000)
                        else:
                            self.window.status.setText(message)
                self.pondle_window.poll()
                self.pondle_cursor, pondle, count = self.history.pondles_since(self.pondle_cursor)
                if pondle is not None:
                    self.pondle_pending = pondle
                    self.pondle_pending_count += count
                if self.mode == "paused" or not self.pondle_notifications:
                    self.pondle_pending = None
                    self.pondle_pending_count = 0
                elif self.pondle_pending is not None and time.monotonic() - self.pondle_last_popup >= 2:
                    pondle, count = self.pondle_pending, self.pondle_pending_count
                    self.pondle_pending = None
                    self.pondle_pending_count = 0
                    self.pondle_last_popup = time.monotonic()
                    self.last_notification = "pondle"
                    self.dance.notify()
                    message = describe_pondle(pondle) + (f" (+{count - 1} more)" if count > 1 else "")
                    # Keep result text off lock screens/OS notification logs.
                    if QSystemTrayIcon.isSystemTrayAvailable():
                        self.tray.showMessage("Potbot Â· Pondle received", message[:240],
                                              QSystemTrayIcon.MessageIcon.Information, 5000)
                    else:
                        self.window.status.setText(message)
                self.progress_cursor, updates = self.history.progress_since(self.progress_cursor)
                if updates and self.cue_window.isVisible() and self.cue_follow:
                    self.refresh_cues()
                for update in updates:
                    self.progress_notifications.apply(
                        update, popup=self.mode != "paused" and self.cue_notifications)
                self.cue_cursor, cues, count = self.history.cues_since(
                    self.cue_cursor, limit=1, prefer_face=True, include_progress=False)
                if count:
                    if self.cue_window.isVisible() and self.cue_follow:
                        self.refresh_cues()
                    if (self.cue_pending is None or "face_preview" not in self.cue_pending["details"]
                            or "face_preview" in cues[-1]["details"]):
                        self.cue_pending = cues[-1]
                    self.cue_pending_count += count
                if self.mode == "paused" or not self.cue_notifications:
                    self.cue_pending = None
                    self.cue_pending_count = 0
                elif self.cue_pending and time.monotonic() - self.cue_last_popup >= 2 and self.tray.isVisible():
                    cue, count = self.cue_pending, self.cue_pending_count
                    self.cue_pending = None
                    self.cue_pending_count = 0
                    self.cue_last_popup = time.monotonic()
                    suffix = f" (+{count - 1} more)" if count > 1 else ""
                    self.last_notification = "cue"
                    self.dance.notify()
                    preview = cue_face_pixmap(cue)
                    if not preview.isNull():
                        self.face_popup.present(cue, preview, count)
                    else:
                        self.tray.showMessage(f"{cue['producer']} Â· CUE{suffix}",
                                              cue['summary'][:180] + " Â· " + cue['subject'][:100],
                                              QSystemTrayIcon.MessageIcon.Information, 4000)
            except Exception as exc:
                self.window.status.setText(f"History unavailable ({type(exc).__name__})")

        def show_next(self):
            if self.mode == "paused" or not self.pending or self.loader.busy("popup"):
                return
            frame = self.pending.popleft()
            self.popup.show_frame(frame, len(self.pending))

        def close(self):
            self.approval_poller.close()
            if self.approval_popup is not None:
                self.approval_popup.close()
            self.dance.stop()
            self.poll_timer.stop()
            self.show_timer.stop()
            self.popup.dismiss()
            self.face_popup.dismiss()
            self.progress_notifications.close()
            self.window.close_pages()
            self.loader.close()
            self.workflow_window.shutdown()
            self.asset_window.hide()
            self.pondle_window.close()
            self.cue_window.close()
            self.tray.hide()
            if not self.receiver.close():
                logging.warning("Receiver did not stop before shutdown deadline")

    app = QApplication([sys.argv[0]])
    app.setApplicationName("VibeFlow")
    app.setOrganizationName("RasterMoves")
    app.setWindowIcon(tray_icon())
    app.setQuitOnLastWindowClosed(False)
    # Allow previews of the bounded large images accepted by the receiver.
    # QImageReader may still reject an image on resource exhaustion.
    QImageReader.setAllocationLimit(512)
    try:
        history = History(args.history_dir)
    except (OSError, RuntimeError, ValueError, sqlite3.Error) as exc:
        QMessageBox.critical(None, "VibeFlow", f"Cannot open history ({type(exc).__name__}).")
        return 1
    lock = QLockFile(str(history.root / "tray.lock"))
    lock.setStaleLockTime(0)
    if not lock.tryLock(0):
        QMessageBox.information(None, "VibeFlow", "A tray instance is already using this archive, or the lock is unavailable.")
        return 1
    try:
        controller = Controller(app, history)
        if owner is not None:
            # Tick on the GUI event loop, not in the IPC server thread.
            from .moves_supervisor import HEARTBEAT_INTERVAL
            heartbeat_timer = QTimer(app)
            heartbeat_timer.timeout.connect(owner.beat)
            heartbeat_timer.start(int(HEARTBEAT_INTERVAL * 1000))
            owner.beat()
        # Optional offscreen smoke mode runs the real Qt setup and shutdown.
        if args.smoke_test:
            def smoke():
                frames = history.recent(limit=1)
                discoveries = history.recent_cues(limit=1)
                pondles = history.recent_pondles(limit=1)
                _, progress = history.progress_snapshot()
                if progress:
                    controller.progress_notifications.open()
                if pondles:
                    controller.pondle_window.focus()
                if discoveries:
                    controller.show_cues()
                    face = cue_face_pixmap(discoveries[0])
                    if not face.isNull():
                        controller.face_popup.present(discoveries[0], face)
                if frames:
                    controller.show_history(frames[0].id)
                    controller.popup.show_frame(frames[0])
                def check():
                    if pondles and (controller.pondle_window.list.count() == 0 or
                                    (pondles[0]["text"] or "") not in controller.pondle_window.detail.toPlainText()):
                        app.exit(5)
                    elif discoveries and (controller.cue_list.count() == 0 or
                                        controller.cue_list.item(0).data(Qt.ItemDataRole.UserRole)["id"] != discoveries[0]["id"]):
                        app.exit(3)
                    elif discoveries and "face_preview" in discoveries[0]["details"] and (
                            controller.cue_preview.pixmap().isNull() or controller.face_popup.preview.pixmap().isNull()
                            or ("face_embedding" in discoveries[0]["details"] and not controller.cue_copy_embedding.isEnabled())):
                        app.exit(4)
                    elif progress and (len(controller.progress_notifications.cards) != len(progress)
                            or any(controller.progress_notifications.cards[progress_key(update)].event != update
                                   for update in progress)):
                        app.exit(6)
                    elif frames and (controller.popup.frame_id != frames[0].id or
                                   controller.popup.preview.pixmap() is None or
                                   controller.popup.preview.pixmap().isNull()):
                        app.exit(2)
                    else:
                        app.quit()
                QTimer.singleShot(1200, check)
            QTimer.singleShot(100, smoke)
        return app.exec()
    finally:
        lock.unlock()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--history-dir", type=Path, default=history_directory(), help="Private local PNG archive")
    parser.add_argument("--show-history", action="store_true", help="Open history on launch")
    parser.add_argument("--no-popups", action="store_true", help="Receive and archive without notifications")
    parser.add_argument("--preview-latest", action="store_true",
                        help="Preview the latest saved bitmap on launch, respecting the notification mode")
    parser.add_argument("--version", action="version", version=f"VibeFlow {__version__}")
    parser.add_argument("--check-runtime", action="store_true",
                        help="Check tray and socket dependencies without starting the tray")
    parser.add_argument("--smoke-test", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    dependency = "PySide6"
    try:
        from PySide6.QtWidgets import QSystemTrayIcon  # noqa: F401
        dependency = "aiohttp"
        from aiohttp import NamedPipeConnector, UnixConnector, web  # noqa: F401
        if not hasattr(web, "NamedPipeSite" if os.name == "nt" else "UnixSite"):
            raise ImportError("Missing local socket support", name="aiohttp.web")
        dependency = "socketio"
        import socketio  # noqa: F401
    except (ImportError, OSError) as exc:
        name = getattr(exc, "name", None) or dependency
        parser.exit(1, f"VibeFlow cannot load {name}. Install danceflow-vibeflow "
                       "with its dependencies into this Python environment.\n")
    if args.check_runtime:
        print("VibeFlow tray and socket dependencies are ready.")
        return 0
    if args.smoke_test:
        # Packaging tests must not elect a real account-wide tray.
        return run_gui(args)
    from .moves_supervisor import TrayOwner
    owner = TrayOwner()
    try:
        if not owner.claim():
            logging.info("VibeFlow is already running")
            return 0
        owner.start()
        return run_gui(args, owner)
    except (OSError, RuntimeError, ValueError) as exc:
        logging.error("Cannot start VibeFlow (%s)", type(exc).__name__)
        return 1
    finally:
        owner.close()


if __name__ == "__main__":
    raise SystemExit(main())
