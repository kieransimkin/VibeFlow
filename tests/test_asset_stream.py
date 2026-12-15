"""General asset transfers are byte-exact, bounded and independent of bitmap history."""
import hashlib
import json
import os
from pathlib import Path
import time

import pytest
from PIL import Image

from danceflow_vibeflow import moves
from danceflow_vibeflow import asset_stream as a
from danceflow_vibeflow.moves_receiver import History, Receiver
from danceflow_vibeflow.temporary import TemporaryDirectory


def envelope(**extra):
    return dict(asset_schema=1, producer="FrameRudiments", pid=42, instance_id="a"*32,
                asset_id="b"*32, sequence=1, job_id="job", operation="render",
                timestamp_ns=1, **extra)


def begin(payload, **extra):
    m = envelope(part="begin", name="movie.mp4", size_bytes=len(payload), kind="video",
                 stage="final", media_type="video/mp4")
    m.update(extra)
    return m


def receiver(tmp_path):
    root = tmp_path / "history"
    root.mkdir(mode=0o700 if os.name != "nt" else 0o777)
    history = a.AssetArchive(root)
    record = {"producer": "FrameRudiments", "pid": 42, "instance_id": "a"*32}
    return history, a.AssetReceiver(history, record)


def test_exact_asset_and_restart(tmp_path):
    h, r = receiver(tmp_path)
    data = b"movie bytes" * 100
    r.receive(begin(data), b"")
    r.receive(envelope(part="chunk", offset=0), data[:123])
    assert h.latest_id() == 0
    r.receive(envelope(part="chunk", offset=123), data[123:])
    result = r.receive(envelope(part="end", size_bytes=len(data), sha256=hashlib.sha256(data).hexdigest()), b"")
    assert result.path.read_bytes() == data and result.path.suffix == ".mp4"
    assert a.AssetArchive(h.root).recent()[0] == result
    assert not list(h.files.rglob("*.part"))


@pytest.mark.parametrize("name", ["../private", "C:\\file", ".", "foo/bar", "a\nname"])
def test_names_never_select_paths(tmp_path, name):
    h, r = receiver(tmp_path)
    with pytest.raises(ValueError):
        r.receive(begin(b"hi", name=name), b"")
    assert h.latest_id() == 0
    assert not list(h.files.rglob("*.part"))


def test_unknown_format_and_empty_file(tmp_path):
    h, r = receiver(tmp_path)
    r.receive(begin(b"", name="custom.scene-format"), b"")
    record = r.receive(envelope(part="end", size_bytes=0, sha256=hashlib.sha256(b"").hexdigest()), b"")
    assert record.metadata["name"] == "custom.scene-format"
    assert record.path.suffix == ".bin" and record.path.read_bytes() == b""


@pytest.mark.parametrize("failure", ["hash", "offset", "identity", "abort", "disconnect"])
def test_partial_asset_never_committed(tmp_path, failure):
    h, r = receiver(tmp_path)
    r.receive(begin(b"123"), b"")
    if failure == "abort":
        r.receive(envelope(part="abort"), b"")
    elif failure == "disconnect":
        r.close()
    elif failure == "hash":
        r.receive(envelope(part="chunk", offset=0), b"123")
        with pytest.raises(ValueError):
            r.receive(envelope(part="end", size_bytes=3, sha256="0"*64), b"")
    elif failure == "identity":
        with pytest.raises(ValueError):
            r.receive({**envelope(part="chunk", offset=0), "pid": 99}, b"123")
    else:
        with pytest.raises(ValueError):
            r.receive(envelope(part="chunk", offset=1), b"123")
    assert h.latest_id() == 0
    assert not list(h.files.rglob("*.part"))


def test_named_and_legacy_discovery(tmp_path):
    pid = os.getpid()
    for producer in ("RasterMoves", "FrameRudiments"):
        service = moves.MovesService(tmp_path, producer=producer)
        record = dict(schema=1, pid=pid, producer=producer, endpoint=service.path,
                      instance_id=service.instance_id, token="a"*32,
                      transport="named-pipe" if os.name == "nt" else "unix",
                      capabilities=["moves", "assets"])
        service.descriptor.write_text(json.dumps(record), encoding="utf-8")
    found = moves.discover(tmp_path)
    assert {r["producer"] for r in found} == {"RasterMoves", "FrameRudiments"}
    assert len({r["endpoint"] for r in found}) == 2
    assert len({r["instance_id"] for r in found}) == 2


def test_no_subscriber_no_read(tmp_path):
    s = moves.MovesService(tmp_path, producer="FrameRudiments")
    assert s.publish_file(object()) is False
    assert s.publish_bytes(object(), name="bad") is False


def test_transfer_multi_chunk_and_file_change(tmp_path, monkeypatch):
    h, r = receiver(tmp_path)
    data = b"abcdefghij"
    file = tmp_path / "sample.mov"
    file.write_bytes(data)
    s = moves.MovesService(tmp_path, producer="FrameRudiments")
    s.pid = os.getpid()
    s.instance_id = "a"*32
    r.record["pid"] = s.pid
    s.asset_interested.set()
    monkeypatch.setattr(a, "CHUNK_SIZE", 3)
    monkeypatch.setattr(a, "_await", lambda service, coro: __import__('asyncio').run(coro))
    async def peers():
        return ("peer",)
    events = []
    async def send(peers, metadata, payload):
        events.append(metadata["part"])
        r.receive(metadata, payload)
        return peers
    monkeypatch.setattr(s, "asset_peers", peers)
    monkeypatch.setattr(s, "send_asset", send)
    assert s.publish_file(file)
    assert events == ["begin", "chunk", "chunk", "chunk", "chunk", "end"]
    assert h.recent()[0].path.read_bytes() == data
    # A mutable file is aborted instead of silently claiming an exact transfer.
    async def mutate(peers, metadata, payload):
        result = await send(peers, metadata, payload)
        if metadata["part"] == "begin":
            with file.open("ab") as stream:
                stream.write(b"!")
        return result
    monkeypatch.setattr(s, "send_asset", mutate)
    assert not s.publish_file(file)
    assert h.latest_id() == 1 and not list(h.files.rglob("*.part"))


def test_real_two_producers_same_pid(tmp_path):
    pytest.importorskip("socketio")
    pytest.importorskip("aiohttp")
    # Short path for Unix socket limits, including macOS.
    with TemporaryDirectory(prefix="vf-ipc-", dir=Path("/tmp").resolve() if os.name != "nt" else None) as scratch:
        directory = Path(scratch) / "ipc"
        r = moves.MovesService(directory).start()
        f = moves.MovesService(directory, producer="FrameRudiments").start()
        history = History(tmp_path / "history")
        recv = Receiver(history, directory, interval=.05).start()
        try:
            end = time.monotonic() + 10
            while time.monotonic() < end and not (r.interested.is_set() and f.asset_interested.is_set()):
                time.sleep(.025)
            assert r.interested.is_set() and f.asset_interested.is_set()
            r.publish(Image.new("RGB", (4, 4), "red"), "final")
            payload = os.urandom(a.CHUNK_SIZE + 100)
            assert f.publish_bytes(payload, name="example.wav", kind="audio")
            assert history.stats()[0] == 1
            assert history.assets.recent()[0].path.read_bytes() == payload
        finally:
            recv.close(); f.close(); r.close()
