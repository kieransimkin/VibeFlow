"""Model-free CUE contract, independent bitmap channel, actual local IPC when installed."""
import asyncio
import base64
from io import BytesIO
import struct
import os
from pathlib import Path
import queue
import threading
import time

import pytest
from danceflow_vibeflow import cues, moves
from danceflow_vibeflow.moves_receiver import History, Receiver
from danceflow_vibeflow.temporary import TemporaryDirectory


def content(**changes):
    return {**dict(producer="PixelCue", kind="tags.discovered", subject="synthetic.png",
                   evidence="interpretation", summary="1 model tag", details={"tags": ["blue"]}), **changes}


def event(sequence=1, **changes):
    return {**content(), "schema": 1, "pid": 42, "instance_id": "a" * 32,
            "sequence": sequence, "timestamp_ns": 123, **changes}


def test_checked_content_snapshots_and_bounds():
    original = content()
    snap = cues.checked_content(original)
    original["details"]["tags"].append("green")
    assert snap["details"]["tags"] == ["blue"]
    for changed in (dict(details={"data": "x" * cues.MAX_BYTES}), dict(details={"nan": float("nan")}),
                    dict(details={"bytes": b"private"}), dict(kind="/bad"), dict(evidence="verified"), dict(extra=True)):
        with pytest.raises(ValueError):
            cues.checked_content(content(**changed))


def test_archive_deduplicates_cues_without_touching_bitmaps(tmp_path):
    history = History(tmp_path / "history")
    record = dict(pid=42, instance_id="a" * 32, producer="PixelCue")
    history.put_cue(record, event())
    history.put_cue(record, event())
    history.put_cue(record, event(2))
    assert history.stats() == (0, 0)
    high, rows, count = history.cues_since(0, limit=1)
    assert high == history.latest_cue_id() and count == 2 and rows[0]["sequence"] == 2
    assert history.recent_cues(before=high)[0]["sequence"] == 1
    for changed in (dict(pid=43), dict(producer="Other"), dict(instance_id="b" * 32), dict(schema=True), dict(sequence=0), dict(details={"data": "x" * cues.MAX_BYTES})):
        with pytest.raises(ValueError):
            history.put_cue(record, event(**changed))
    assert history.latest_cue_id() == high
    assert not list(history.images.iterdir())


def test_group_membership_is_independent(tmp_path):
    svc = moves.MovesService(tmp_path / "ipc")
    svc.subscribers, svc.asset_subscribers, svc.cue_subscribers = {"both"}, set(), {"both", "cue-only"}
    svc.interested.set()
    svc.cue_interested.set()
    svc._forget("both")
    assert not svc.interested.is_set() and svc.cue_interested.is_set()
    assert svc.cue_subscribers == {"cue-only"}
    svc._forget("cue-only")
    assert not svc.cue_interested.is_set()


def test_enqueue_is_bounded_and_disabled(monkeypatch):
    monkeypatch.setattr(cues, "_queue", queue.Queue(maxsize=1))
    class AlreadyRunning:
        def is_alive(self): return True
    monkeypatch.setattr(cues, "_worker", AlreadyRunning())
    monkeypatch.delenv("VIBEFLOW_CUES", raising=False)
    monkeypatch.delenv("VIBEFLOW_MOVES", raising=False)
    assert cues.publish_cue(**content())
    assert not cues.publish_cue(**content())
    assert cues._queue.qsize() == 1
    monkeypatch.setenv("VIBEFLOW_CUES", "0")
    assert not cues.publish_cue(**content())


def test_live_cue_and_bitmap_ipc(tmp_path):
    pytest.importorskip("socketio")
    pytest.importorskip("aiohttp")
    from PIL import Image
    with TemporaryDirectory(prefix="vf-cue-", dir=Path("/tmp").resolve() if os.name != "nt" else None) as scratch:
        directory = Path(scratch) / "ipc"
        history = History(tmp_path / "history")
        svc = moves.MovesService(directory, producer="PixelCue").start()
        receiver = Receiver(history, directory, interval=.05).start()
        try:
            assert svc.cue_interested.wait(8)
            assert svc.interested.wait(8)
            face = face_content()
            svc.publish_cue(face)
            svc.publish(Image.new("RGB", (4, 3)), "final")
            assert history.recent_cues()[0]["details"] == face["details"]
            assert history.recent()[0].metadata["stage"] == "final"
            assert history.recent_cues()[0]["sequence"] != history.recent()[0].metadata["sequence"]
        finally:
            receiver.close()
            svc.close()


def face_content(vector=None, **changes):
    from PIL import Image
    vector = [0.12345678901234567, -0.5] * 2048 if vector is None else vector
    stream = BytesIO()
    Image.new("RGB", (64, 48), "blue").save(stream, "JPEG")
    return content(kind="face.detected", details={
        "face_embedding": {"encoding": "f64le-base64", "dimensions": len(vector), "model": "fixture",
                           "role": "sample", "data": base64.b64encode(struct.pack(f"<{len(vector)}d", *vector)).decode("ascii")},
        "face_preview": {"mime_type": "image/jpeg", "width": 64, "height": 48,
                         "data": base64.b64encode(stream.getvalue()).decode("ascii")}}, **changes)


def test_face_payload_full_size_archive_and_restart(tmp_path):
    source = face_content()
    checked = cues.checked_content(source)
    assert len(cues.decode_face_embedding(checked["details"]["face_embedding"])) == 4096
    history = History(tmp_path / "history")
    record = dict(pid=42, instance_id="a" * 32, producer="PixelCue")
    history.put_cue(record, event(**source))
    history.put_cue(record, event(2))
    reloaded = History(history.root).recent_cues()[1]
    assert reloaded["details"] == source["details"]
    assert cues.decode_face_embedding(reloaded["details"]["face_embedding"]) == tuple([0.12345678901234567, -0.5] * 2048)
    assert cues.decode_face_preview(reloaded["details"]["face_preview"]).startswith(b"\xff\xd8")
    high, rows, count = history.cues_since(0, limit=1, prefer_face=True)
    assert count == 2 and rows[0]["kind"] == "face.detected" and high == history.latest_cue_id()
    assert history.stats() == (0, 0)


@pytest.mark.parametrize("bad", ["nan", "length", "role", "jpeg", "dimensions", "base64", "other-kind", "other-metadata"])
def test_reject_malformed_face_content(bad):
    payload = face_content([0.1, 0.2])
    details = payload["details"]
    if bad == "nan":
        details["face_embedding"]["data"] = base64.b64encode(struct.pack("<2d", float("nan"), 0)).decode("ascii")
    elif bad == "length":
        details["face_embedding"]["dimensions"] = 3
    elif bad == "role":
        details["face_embedding"]["role"] = "centroid"
    elif bad == "jpeg":
        details["face_preview"]["data"] = base64.b64encode(b"not an image").decode("ascii")
    elif bad == "dimensions":
        details["face_preview"]["width"] = 192
    elif bad == "base64":
        details["face_embedding"]["data"] += "!"
    elif bad == "other-kind":
        payload["kind"] = "tags.discovered"
    else:
        details["unbounded"] = "x" * cues.MAX_BYTES
    with pytest.raises(ValueError):
        cues.checked_content(payload)
