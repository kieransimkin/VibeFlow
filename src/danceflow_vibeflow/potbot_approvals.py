"""Read-only local Potbot approval notices. The tray never holds approval tokens."""
from __future__ import annotations

import json
import re
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

NOTICE_URL = "http://127.0.0.1:3100/api/ui/approval-notices"
REVIEW_URL = "http://127.0.0.1:3100/approvals"  # explicit remote fallback only
REVIEW_SOCKET = "potbot-native-approvals-v1"


def request_native_review(parent, done):
    """Queue a focus-only review request on the tray's Qt event loop."""
    from PySide6.QtCore import QTimer
    from PySide6.QtNetwork import QLocalSocket

    socket = QLocalSocket(parent)
    timer = QTimer(socket)
    timer.setSingleShot(True)
    finished = False
    received = bytearray()

    def finish(ok):
        nonlocal finished
        if finished:
            return
        finished = True
        timer.stop()
        socket.abort()
        socket.deleteLater()
        done(ok)

    def send():
        if socket.write(b"review-v1\n") != len(b"review-v1\n"):
            finish(False)
        else:
            socket.flush()

    def read():
        if finished:
            return
        received.extend(bytes(socket.read(4-len(received))))
        if len(received) >= 3:
            finish(bytes(received) == b"ok\n")

    socket.connected.connect(send)
    socket.readyRead.connect(read)
    socket.errorOccurred.connect(lambda _error: finish(False))
    socket.disconnected.connect(lambda: finish(False))
    timer.timeout.connect(lambda: finish(False))
    timer.start(1500)
    socket.connectToServer(REVIEW_SOCKET)
    return socket


@dataclass(frozen=True)
class Notice:
    count: int
    browsers: int
    tools: int
    fingerprint: str
    complete: bool


def parse_notice(raw: bytes) -> Notice:
    if not raw or len(raw) > 2048:
        raise ValueError("Invalid approval notice size")
    def unique(pairs):
        value = {}
        for k, v in pairs:
            if k in value:
                raise ValueError("Duplicate approval notice field")
            value[k] = v
        return value
    data = json.loads(raw, object_pairs_hook=unique)
    if (not isinstance(data, dict) or set(data) != {"schema", "count", "browserCount", "toolCount", "fingerprint", "complete"}
            or data["schema"] != "potbot.approval-notices/v1"
            or any(type(data[k]) is not int or not 0 <= data[k] <= 256 for k in ("count", "browserCount", "toolCount"))
            or data["count"] != data["browserCount"] + data["toolCount"]
            or not isinstance(data["fingerprint"], str) or not re.fullmatch(r"[a-f0-9]{64}", data["fingerprint"])
            or type(data["complete"]) is not bool):
        raise ValueError("Invalid approval notice")
    return Notice(data["count"], data["browserCount"], data["toolCount"], data["fingerprint"], data["complete"])


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def fetch_notice() -> Notice:
    # Explicit loopback host, no environment proxy, cookies, auth or redirects.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    req = urllib.request.Request(NOTICE_URL, headers={"Accept": "application/json"}, method="GET")
    with opener.open(req, timeout=8) as response:
        if response.status != 200 or response.headers.get_content_type() != "application/json":
            raise ValueError("Approval notice unavailable")
        return parse_notice(response.read(2049))


class NoticeTracker:
    def __init__(self):
        self.fingerprint = None

    def observe(self, notice: Notice) -> Notice | None:
        if notice.count == 0:
            if notice.complete:
                self.fingerprint = None
            return None
        if notice.fingerprint == self.fingerprint:
            return None
        self.fingerprint = notice.fingerprint
        return notice


class ApprovalPoller:
    """One bounded read at a time; call poll from the GUI timer, never block it."""
    def __init__(self, fetch=fetch_notice, clock=time.monotonic):
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="potbot-approval-notices")
        self._fetch, self._clock = fetch, clock
        self._future = None
        self._next = 0.0
        self._tracker = NoticeTracker()

    def poll(self, enabled=True):
        if self._future is not None:
            if not self._future.done():
                return None
            future, self._future = self._future, None
            try:
                notice = future.result()
            except Exception:
                notice = None
            if enabled and notice is not None:
                return self._tracker.observe(notice)
        if enabled and self._clock() >= self._next:
            self._future = self._pool.submit(self._fetch)
            self._next = self._clock() + 5
        return None

    def close(self):
        self._pool.shutdown(wait=False, cancel_futures=True)
