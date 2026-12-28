import json

import pytest

from danceflow_vibeflow.potbot_approvals import NoticeTracker, NOTICE_URL, REVIEW_URL, parse_notice


BASE = {"schema": "potbot.approval-notices/v1", "count": 2, "browserCount": 1,
        "toolCount": 1, "fingerprint": "a" * 64, "complete": True}


def notice(**changes):
    return parse_notice(json.dumps({**BASE, **changes}).encode())


def test_fixed_local_read_and_review_urls():
    assert NOTICE_URL == "http://127.0.0.1:3100/api/ui/approval-notices"
    assert REVIEW_URL == "http://127.0.0.1:3100/approvals"


@pytest.mark.parametrize("changes", [{"url": "https://evil.example/"}, {"token": "secret"}, {"count": 99}, {"browserCount": True}, {"fingerprint": "bad"}, {"complete": "true"}, {"schema": "wrong"}])
def test_malformed_and_action_metadata_rejected(changes):
    with pytest.raises(ValueError):
        notice(**changes)


def test_duplicate_and_large_documents_rejected():
    with pytest.raises(ValueError):
        parse_notice(b'{"count":1,"count":2}')
    with pytest.raises(ValueError):
        parse_notice(b" " * 2049)


def test_one_prompt_per_current_set_and_no_false_clear():
    tracker=NoticeTracker()
    first=notice();assert tracker.observe(first)==first
    assert tracker.observe(first) is None
    assert tracker.observe(notice(count=0,browserCount=0,toolCount=0,complete=False)) is None
    assert tracker.observe(first) is None
    second=notice(fingerprint="b"*64)
    assert tracker.observe(second)==second
    assert tracker.observe(notice(count=0,browserCount=0,toolCount=0)) is None
    assert tracker.observe(second)==second

def test_native_review_request_is_focus_only_and_async(monkeypatch):
    import os
    from pathlib import Path
    from uuid import uuid4
    from danceflow_vibeflow.temporary import TemporaryDirectory

    if os.name == "nt":
        _exercise_native_review(monkeypatch, "vibeflow-test-" + uuid4().hex)
    else:
        # QLocalServer resolves a relative name under the process temporary
        # directory. The CI scratch wrapper uses nested paths that can exceed
        # sockaddr_un.sun_path (especially on macOS). Keep this synthetic
        # socket in a short, private, preflighted directory, exactly as the
        # other real Unix-domain IPC fixtures do.
        with TemporaryDirectory(prefix="vf-review-", dir=Path("/tmp").resolve()) as scratch:
            name = str(Path(scratch) / "review")
            assert len(os.fsencode(name)) < 100
            _exercise_native_review(monkeypatch, name)


def _exercise_native_review(monkeypatch, name):
    import time
    from PySide6.QtCore import QCoreApplication, QObject
    from PySide6.QtNetwork import QLocalServer
    from danceflow_vibeflow import potbot_approvals as review

    app = QCoreApplication.instance() or QCoreApplication([])
    parent = QObject()
    monkeypatch.setattr(review, "REVIEW_SOCKET", name)
    results = []
    received = []
    server = QLocalServer(parent)
    assert server.listen(name), server.errorString()

    def accept():
        socket = server.nextPendingConnection()
        def read():
            if socket.bytesAvailable() < len(b"review-v1\n"):
                return
            received.append(bytes(socket.readAll()))
            socket.write(b"ok\n")
            socket.flush()
        socket.readyRead.connect(read)
        read()

    try:
        server.newConnection.connect(accept)
        review.request_native_review(parent, results.append)
        deadline = time.monotonic() + 3
        while not results and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(.005)
        assert results == [True]
        assert received == [b"review-v1\n"]
        server.close()
        results.clear()
        review.request_native_review(parent, results.append)
        deadline = time.monotonic() + 3
        while not results and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(.005)
        assert results == [False]
    finally:
        server.close()

def test_new_notice_prefers_native_confirmation_without_toast(monkeypatch):
    import ast
    import inspect
    from pathlib import Path
    from types import SimpleNamespace
    from danceflow_vibeflow import potbot_approvals as review
    import danceflow_vibeflow.moves_tray as tray

    source = Path(inspect.getfile(tray)).read_text(encoding="utf-8")
    tree = ast.parse(source)
    method = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)
                  and n.name == "prompt_potbot_approval")
    namespace = {"__package__": "danceflow_vibeflow"}
    exec(compile(ast.Module(body=[method], type_ignores=[]), "<tray-notice>", "exec"), namespace)
    callbacks = []
    fallback = []
    monkeypatch.setattr(review, "request_native_review", lambda parent, done: callbacks.append(done))
    owner = SimpleNamespace(app=object(), approval_notifications=True,
                            prompt_potbot_approval_fallback=fallback.append)
    send=namespace["prompt_potbot_approval"]
    n=notice()
    send(owner,n)
    send(owner,n)
    assert len(callbacks)==1 and not fallback
    callbacks.pop()(True)
    assert not fallback
    send(owner,n)
    callbacks.pop()(False)
    assert fallback==[n]
