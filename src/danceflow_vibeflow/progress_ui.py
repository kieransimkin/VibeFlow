"""Shared Qt progress cards for any CUE producer. No model or approval authority."""

from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QApplication, QLabel, QProgressBar, QPushButton, QScrollArea,
    QVBoxLayout, QHBoxLayout, QWidget,
)

from .progress import progress_key


def _plain(text=""):
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    return label


class ProgressCard(QWidget):
    def __init__(self, event):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(5, 5, 5, 5)
        self.title = _plain()
        self.subject = _plain()
        self.status = _plain()
        self.bar = QProgressBar()
        self.bar.setTextVisible(True)
        for widget in (self.title, self.subject, self.bar, self.status):
            layout.addWidget(widget)
        self.apply(event)

    def apply(self, event):
        self.event = event
        progress = event["details"]["progress"]
        state = progress["state"]
        self.title.setText(f"{event['producer']} | {event['summary'][:180]}")
        self.subject.setText(event["subject"][:140])
        measured = progress["value"] is not None
        when = datetime.fromtimestamp(event["received_ns"] / 1e9).strftime("%H:%M:%S")
        pretty = {"running":"Last reported running", "completed":"Completed",
                  "failed":"Failed", "uncertain":"Outcome uncertain",
                  "cancelled":"Cancelled"}[state]
        if measured:
            self.bar.setRange(0, progress["maximum"])
            self.bar.setValue(progress["value"])
            self.bar.setFormat("%v / %m (%p%)")
            self.bar.show()
        elif state == "running":
            self.bar.setRange(0, 0)
            self.bar.show()
            pretty += " (progress not measured)"
        else:
            # A terminal state is not a measurement: never fill an unknown bar.
            self.bar.setRange(0, 1)
            self.bar.setValue(0)
            self.bar.hide()
        self.status.setText(f"{pretty} | {when}")


class ProgressNotifications(QWidget):
    """Correlate cards by producer, CUE kind and stable update ID."""
    MAX_CARDS = 32

    def __init__(self, tray):
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint
                         | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.tray = tray
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setWindowTitle("VibeFlow progress notifications")
        self.setObjectName("progressNotifications")
        self.setStyleSheet(
            "QWidget#progressNotifications { background: #182431; border: 1px solid #53687d; }"
            "QLabel { color: #f2f6fc; }"
            "QPushButton { color: #f2f6fc; background: #30455a; padding: 5px; }"
            "QScrollArea, QScrollArea QWidget { background: #182431; }"
            "QProgressBar { color: #f2f6fc; border: 1px solid #53687d; text-align: center; }"
            "QProgressBar::chunk { background: #509aab; }"
        )
        self.resize(390, 340)
        outer = QVBoxLayout(self)
        header = QHBoxLayout()
        header.addWidget(_plain("VIBEFLOW | PROGRESS"), 1)
        button = QPushButton("Dismiss")
        button.clicked.connect(self.dismiss)
        header.addWidget(button)
        outer.addLayout(header)
        self.empty = _plain("No progress notifications received.")
        outer.addWidget(self.empty)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        content = QWidget()
        self.cards_layout = QVBoxLayout(content)
        self.cards_layout.addStretch(1)
        self.scroll.setWidget(content)
        outer.addWidget(self.scroll, 1)
        self.cards = {}
        self.dismissed = set()
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.hide)

    def apply(self, event, *, popup=False):
        key = progress_key(event)
        card = self.cards.get(key)
        if card is None:
            if len(self.cards) >= self.MAX_CARDS:
                oldest = min(self.cards, key=lambda k: self.cards[k].event["id"])
                previous = self.cards.pop(oldest)
                self.cards_layout.removeWidget(previous)
                previous.deleteLater()
                self.dismissed.discard(oldest)
            card = ProgressCard(event)
            self.cards[key] = card
        else:
            before = card.event["details"]["progress"]
            after = event["details"]["progress"]
            if before["state"] != "running" or after["revision"] <= before["revision"]:
                return
            card.apply(event)
            self.cards_layout.removeWidget(card)
        self.cards_layout.insertWidget(0, card)
        self.empty.hide()
        if popup and key not in self.dismissed:
            self.open()
            if all(c.event["details"]["progress"]["state"] != "running" for c in self.cards.values()):
                self.timer.start(5000)

    def open(self):
        self.timer.stop()
        tray_rect = self.tray.geometry()
        screen = QApplication.screenAt(tray_rect.center()) if tray_rect.isValid() else None
        screen = screen or QApplication.primaryScreen()
        if screen is not None:
            area = screen.availableGeometry()
            x = max(area.left(), area.right() - self.width() - 12)
            y = max(area.top(), area.bottom() - self.height() - 12)
            if tray_rect.isValid() and tray_rect.center().y() < area.center().y():
                y = area.top() + 12
            self.move(x, y)
        self.show()
        self.raise_()

    def dismiss(self):
        self.timer.stop()
        self.dismissed.update(self.cards)
        self.hide()
