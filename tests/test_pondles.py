"""Separate result contract, durable history and real named IPC when installed."""
import os
from pathlib import Path
import queue
import time
from uuid import uuid4

import pytest

from danceflow_vibeflow import moves, pondles
from danceflow_vibeflow.moves_receiver import History, Receiver
from danceflow_vibeflow.pondle_ui import pondle_details
from danceflow_vibeflow.temporary import TemporaryDirectory


def content(**changes):
    return dict(producer="Potbot", kind="reasoning.result", result_id="b" * 32,
                model="fixture-reasoner", provider="fixture", role="reasoning",
                completed_ns=123, source="hosted", text="Example <b>result</b> 🐸",
                truncated=False, usage={"input_tokens": 3, "output_tokens": 5}, **{}) | changes


def record():
    return dict(producer="Potbot", pid=42, instance_id="a" * 32)


def envelope(**changes):
    return dict(**content(), pid=42, instance_id="a" * 32, schema=1,
                sequence=1, timestamp_ns=456) | changes


@pytest.mark.parametrize("changes", [dict(producer="PixelCue"), dict(kind="model.loading"),
    dict(text="é" * pondles.MAX_TEXT_BYTES), dict(text=None, truncated=True),
    dict(usage={"output_tokens": True}), dict(usage={"other": 3}), dict(usage={}),
    dict(completed_ns=True), dict(role="coding"), dict(result_id="../bad"), dict(extra="prompt"),
    dict(text="\ud800"), dict(source="unknown")])
def test_reject_invalid_content(changes):
    with pytest.raises(ValueError):
        pondles.checked_content(content(**changes))


def test_archive_dedup_and_restart(tmp_path):
    h = History(tmp_path / "history")
    h.put_pondle(record(), envelope())
    h.put_pondle(record(), envelope(sequence=2))
    h.put_pondle(record(), envelope(sequence=3, result_id="c" * 32))
    h = History(h.root)
    high, latest, count = h.pondles_since(0)
    assert count == 2 and high == h.latest_pondle_id() and latest["result_id"] == "c" * 32
    assert h.recent_pondles(before=high)[0]["text"] == content()["text"]
    assert h.latest_cue_id() == 0 and h.stats() == (0, 0)
    assert "<b>result</b>" in pondle_details(latest)
    for change in (dict(pid=43), dict(schema=True), dict(instance_id="d" * 32), dict(sequence=0)):
        with pytest.raises(ValueError):
            h.put_pondle(record(), envelope(**change))
    assert h.latest_pondle_id() == high


def test_group_independence(tmp_path):
    p = moves.MovesService(tmp_path, producer="Potbot")
    q = moves.MovesService(tmp_path, producer="PixelCue")
    assert p.path != q.path and pondles.GROUP in p._groups() and pondles.GROUP not in q._groups()
    p.subscribers, p.asset_subscribers, p.cue_subscribers = set(), set(), {"cue"}
    p.pondle_subscribers.add("p")
    p.pondle_interested.set()
    p.cue_interested.set()
    p._forget("p")
    assert not p.pondle_interested.is_set() and p.cue_interested.is_set()


def test_bounded_queue_and_disable(monkeypatch):
    monkeypatch.setattr(pondles, "_queue", queue.Queue(1))
    class Running:
        def is_alive(self): return True
    monkeypatch.setattr(pondles, "_worker", Running())
    monkeypatch.delenv("VIBEFLOW_MOVES", raising=False)
    monkeypatch.delenv("VIBEFLOW_PONDLES", raising=False)
    fields = {k: v for k, v in content().items() if k not in {"producer", "kind"}}
    assert pondles.publish_pondle(**fields)
    assert not pondles.publish_pondle(**fields)
    monkeypatch.setenv("VIBEFLOW_PONDLES", "0")
    assert not pondles.publish_pondle(**fields)


def test_real_named_pondle_service(tmp_path):
    pytest.importorskip("socketio")
    pytest.importorskip("aiohttp")
    with TemporaryDirectory(prefix="vf-pnd-", dir=Path("/tmp").resolve() if os.name != "nt" else None) as scratch:
        directory = Path(scratch) / "ipc"
        history = History(tmp_path / "history")
        svc = moves.MovesService(directory, producer="Potbot").start()
        receiver = Receiver(history, directory, interval=.05).start()
        try:
            assert svc.pondle_interested.wait(8)
            svc.publish_pondle(content(result_id=uuid4().hex, completed_ns=time.time_ns()))
            assert history.recent_pondles()[0]["model"] == "fixture-reasoner"
            assert history.latest_cue_id() == 0
            assert pondles.GROUP in moves.discover(directory)[0]["capabilities"]
        finally:
            receiver.close()
            svc.close()
