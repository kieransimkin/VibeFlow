"""On-demand file archive UI. No automatic execution or decoding of arbitrary files."""
from __future__ import annotations

from datetime import datetime


def format_size(n):
    for unit, base in (("GiB", 1024**3), ("MiB", 1024**2), ("KiB", 1024)):
        if n >= base:
            return f"{n/base:,.1f} {unit}"
    return f"{n:,} B"


def describe_asset(asset):
    m = asset.metadata
    return f"{m['name']} · {m['producer']} · {format_size(asset.size_bytes)}"


def make_asset_window(owner):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QListWidget, QListWidgetItem, QCheckBox

    class AssetWindow(QWidget):
        def __init__(self):
            super().__init__()
            self.archive = owner.history.assets
            self.setWindowTitle("VibeFlow · Generated assets")
            self.resize(800, 560)
            self.cursor = 0
            self.oldest = None
            self.selected = None
            layout = QVBoxLayout(self)
            controls = QHBoxLayout()
            self.follow = QCheckBox("Follow latest")
            self.follow.setChecked(True)
            controls.addWidget(self.follow)
            refresh = QPushButton("Latest")
            refresh.clicked.connect(self.refresh)
            controls.addWidget(refresh)
            self.older = QPushButton("Load older")
            self.older.clicked.connect(self.load_older)
            controls.addWidget(self.older)
            folder = QPushButton("Open asset archive")
            folder.clicked.connect(lambda: owner.open_path(self.archive.files))
            controls.addWidget(folder)
            layout.addLayout(controls)
            self.list = QListWidget()
            self.list.currentItemChanged.connect(self.selection_changed)
            layout.addWidget(self.list, 1)
            self.details = QLabel("Received files will appear here after verification.")
            self.details.setTextFormat(Qt.TextFormat.PlainText)
            self.details.setWordWrap(True)
            self.details.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            layout.addWidget(self.details)
            self.reveal = QPushButton("Show containing folder")
            self.reveal.setEnabled(False)
            self.reveal.clicked.connect(lambda: owner.open_path(self.selected.path.parent) if self.selected else None)
            layout.addWidget(self.reveal)
            # Don't send arbitrary executable formats to the OS shell. Files
            # are available as archived bytes through the explicit folder action.

        def append(self, assets):
            for asset in assets:
                stamp = datetime.fromtimestamp(asset.received_ns / 1e9).strftime("%H:%M:%S")
                item = QListWidgetItem(stamp + "  " + describe_asset(asset))
                item.setData(Qt.ItemDataRole.UserRole, asset.id)
                self.list.addItem(item)
            if assets:
                self.oldest = assets[-1].id
            self.older.setEnabled(len(assets) == 100)

        def selection_changed(self, item, _previous):
            self.selected = self.archive.get(item.data(Qt.ItemDataRole.UserRole)) if item else None
            self.reveal.setEnabled(self.selected is not None)
            if not self.selected:
                self.details.setText("No completed asset selected")
                return
            a = self.selected
            m = a.metadata
            workflow = m.get("workflow", {})
            self.details.setText(f"{m['name']}\n{m['producer']} · PID {m['pid']} · {m['kind']} · {m['stage']}\n"
                                 f"{m['media_type']} · {format_size(a.size_bytes)}\n"
                                 f"Job: {m['job_id']} · {m['operation']}\n"
                                 + (f"Workflow: {workflow['label']} / {workflow['title']}\n" if workflow else "")
                                 + f"SHA-256: {m['sha256']}\nArchived as: {a.path.name}")

        def refresh(self):
            previous = self.selected.id if self.selected else None
            self.list.clear()
            self.oldest = None
            # Read the cursor first, so an insert during refresh is not lost.
            self.cursor = self.archive.latest_id()
            self.append(self.archive.recent())
            index = next((i for i in range(self.list.count()) if self.list.item(i).data(Qt.ItemDataRole.UserRole) == previous), 0)
            if self.list.count():
                self.list.setCurrentRow(index)

        def load_older(self):
            if self.oldest is not None:
                self.follow.setChecked(False)
                self.append(self.archive.recent(before=self.oldest))

        def poll(self):
            if self.isVisible() and self.follow.isChecked() and self.archive.latest_id() != self.cursor:
                self.refresh()

        def focus(self):
            self.refresh()
            self.showNormal()
            self.raise_()
            self.activateWindow()

    return AssetWindow()
