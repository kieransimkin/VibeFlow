"""Plain-text, paginated Pondle history. Never render model output as HTML."""
from datetime import datetime
import json


def describe_pondle(event):
    return f"{event['provider']}/{event['model']} · {event['role']}"


def pondle_details(event):
    when = datetime.fromtimestamp(event["completed_ns"] / 1e9).strftime("%d %b %Y %H:%M:%S")
    usage = json.dumps(event["usage"], ensure_ascii=False) if event["usage"] else "Not reported"
    text = event["text"] if event["text"] is not None else "[Result text omitted by producer]"
    suffix = "\n\n[Preview truncated by producer]" if event["truncated"] else ""
    return (f"{describe_pondle(event)}\nCompleted: {when}\nSource: {event['source']}\n"
            f"Result: {event['result_id']}\nTokens: {usage}\n\n"
            "Model output — not independently verified or an instruction to execute.\n\n" + text + suffix)


def make_pondle_window(owner):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QListWidget,
                                   QListWidgetItem, QPlainTextEdit, QPushButton, QCheckBox)

    class PondleWindow(QWidget):
        def __init__(self):
            super().__init__()
            self.setWindowTitle("VibeFlow · Pondles")
            self.resize(780, 620)
            self.cursor = 0
            self.oldest = None
            layout = QVBoxLayout(self)
            controls = QHBoxLayout()
            self.follow = QCheckBox("Follow latest")
            self.follow.setChecked(True)
            controls.addWidget(self.follow)
            latest = QPushButton("Latest")
            latest.clicked.connect(self.focus_latest)
            controls.addWidget(latest)
            self.older = QPushButton("Older results")
            self.older.clicked.connect(self.load_older)
            controls.addWidget(self.older)
            layout.addLayout(controls)
            self.list = QListWidget()
            self.list.currentItemChanged.connect(self.select)
            layout.addWidget(self.list, 1)
            self.detail = QPlainTextEdit()
            self.detail.setReadOnly(True)
            layout.addWidget(self.detail, 2)

        def select(self, item, _previous=None):
            self.detail.setPlainText(pondle_details(item.data(Qt.ItemDataRole.UserRole)) if item else "")

        def populate(self, events, selected=None):
            self.list.clear()
            for event in events:
                stamp = datetime.fromtimestamp(event["completed_ns"] / 1e9).strftime("%H:%M:%S")
                item = QListWidgetItem(stamp + " · " + describe_pondle(event))
                item.setData(Qt.ItemDataRole.UserRole, event)
                self.list.addItem(item)
            self.oldest = events[-1]["id"] if events else None
            self.older.setEnabled(len(events) == 100)
            if events:
                self.list.setCurrentRow(next((i for i, e in enumerate(events) if e["id"] == selected), 0))

        def refresh(self):
            item = self.list.currentItem()
            selected = item.data(Qt.ItemDataRole.UserRole)["id"] if item else None
            self.cursor = owner.history.latest_pondle_id()
            self.populate(owner.history.recent_pondles(), selected)

        def load_older(self):
            if self.oldest is not None:
                events = owner.history.recent_pondles(before=self.oldest)
                if events:
                    self.follow.setChecked(False)
                    self.populate(events)
                else:
                    self.older.setEnabled(False)

        def focus_latest(self):
            self.follow.setChecked(True)
            self.refresh()

        def focus(self):
            self.focus_latest()
            self.showNormal()
            self.raise_()
            self.activateWindow()

        def poll(self):
            if self.isVisible() and self.follow.isChecked() and owner.history.latest_pondle_id() != self.cursor:
                self.refresh()

    return PondleWindow()
