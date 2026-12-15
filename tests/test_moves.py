"""No models or GPUs required. Real Socket.IO IPC exercised in a subprocess."""
import asyncio
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
from danceflow_vibeflow.temporary import TemporaryDirectory
import sys
import time

import numpy as np
from PIL import Image
import pytest

from danceflow_vibeflow import moves


def test_png_normalized_pixels_and_no_mutation():
    source = np.array([[[0, .5, 1], [1.1, -.1, .25]]], dtype=np.float32)
    copy = source.copy()
    payload, width, height, mode = moves._encode(source)
    with Image.open(BytesIO(payload)) as result:
        assert result.size == (width, height) == (2, 1)
        assert result.mode == mode == "RGB"
        assert np.asarray(result).tolist() == [[[0, 128, 255], [255, 0, 64]]]
    np.testing.assert_array_equal(source, copy)


def test_png_alpha_and_no_exif():
    image = Image.new("RGBA", (2, 2), (10, 20, 30, 40))
    exif = image.getexif()
    exif[270] = "private source description"
    image.info["exif"] = exif.tobytes()
    payload, *_ = moves._encode(image)
    with Image.open(BytesIO(payload)) as decoded:
        assert decoded.getpixel((0, 0)) == (10, 20, 30, 40)
        assert not decoded.getexif()
    assert image.getexif()[270] == "private source description"


def test_no_subscriber_no_encode(monkeypatch, tmp_path):
    service = moves.MovesService(tmp_path)
    monkeypatch.setattr(moves, "_encode", lambda _: pytest.fail("unexpected encode"))
    service.publish(object(), "tile")
    assert service.sequence == 0


def test_job_context_nested_and_reset(monkeypatch):
    monkeypatch.setattr(moves, "ensure_service", lambda **_: None)
    @moves.bitmap_job("inner")
    def inner():
        return moves._job.get()

    @moves.bitmap_job("outer")
    def outer():
        assert moves._job.get() == inner()
        return inner()

    one = outer()
    two = outer()
    assert one[0] != two[0] and one[1] == two[1] == "outer"
    assert moves._job.get() is None


def test_registry_contract(tmp_path):
    directory = tmp_path / "registry"
    directory.mkdir(mode=0o777 if os.name == "nt" else 0o700)
    pid = os.getpid()
    data = {"schema": 1, "pid": pid, "endpoint": moves.endpoint(pid, directory),
            "instance_id": "test", "token": "a" * 32,
            "transport": "named-pipe" if os.name == "nt" else "unix"}
    (directory / f"{pid}.json").write_text(json.dumps(data))
    (directory / "garbage.json").write_text("{")
    assert moves.discover(directory) == [data]
    assert str(pid) in data["endpoint"]
    if os.name != "nt":
        directory.chmod(0o755)
        with pytest.raises(PermissionError):
            moves.discover(directory)


@pytest.mark.parametrize("producer", ["RasterMoves", "FrameRudiments"])
def test_actual_ipc_binary_group_and_cleanup(tmp_path, producer):
    socketio = pytest.importorskip("socketio")
    aiohttp = pytest.importorskip("aiohttp")
    # macOS limits Unix socket paths to around 104 bytes; keep this fixture short.
    scratch = TemporaryDirectory(prefix="rm-ipc-", dir=Path("/tmp").resolve()) if os.name != "nt" else None
    directory = (Path(scratch.name) if scratch else tmp_path) / "ipc"
    # Use a separate PID even if another test has already started the singleton.
    script = r'''
import sys
from pathlib import Path
import numpy as np
from PIL import Image
from danceflow_vibeflow import moves, moves_supervisor
producer = sys.argv[2]
moves.registry_dir = lambda: Path(sys.argv[1])
tray_attempts = []
moves_supervisor.TrayMonitor = lambda *a: tray_attempts.append(a)
service = moves.ensure_service(producer=producer)
assert service is not None and not tray_attempts
@moves.bitmap_job("synthetic", producer=producer)
def generate():
    for stage in ("tile", "stitched", "final"):
        moves.publish_bitmap(Image.new("RGB", (3, 2), (11, 22, 33)), stage, producer=producer)
    pixels = np.random.default_rng(1).integers(0, 256, (1400, 1400, 3), dtype=np.uint8)
    moves.publish_bitmap(Image.fromarray(pixels), "final", producer=producer)
try:
    for line in sys.stdin:
        if line.strip() == "generate":
            generate()
        elif line.strip() == "quit":
            break
finally:
    service.close()
'''
    env = os.environ.copy()
    source_root = Path(moves.__file__).resolve().parents[1]
    env["PYTHONPATH"] = str(source_root) + os.pathsep + env.get("PYTHONPATH", "")
    env.update(VIBEFLOW_AUTOSTART="0", VIBEFLOW_MOVES="0", RASTERMOVES_MOVES="0", FRAMERUDIMENTS_ASSETS="0")
    child = subprocess.Popen([sys.executable, "-c", script, str(directory), producer], stdin=subprocess.PIPE,
                             stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, env=env)
    def command(line):
        child.stdin.write(line + "\n")
        child.stdin.flush()

    async def exchange(record):
        factory = aiohttp.NamedPipeConnector if os.name == "nt" else aiohttp.UnixConnector
        async with aiohttp.ClientSession(connector=factory(path=record["endpoint"])) as session:
            bad = socketio.AsyncClient(http_session=session, reconnection=False)
            with pytest.raises(socketio.exceptions.ConnectionError):
                await bad.connect("http://localhost", transports=["websocket"], auth={"token": "bad"})
            if bad.connected:
                await bad.disconnect()
        async with aiohttp.ClientSession(connector=factory(path=record["endpoint"])) as session:
            sio = socketio.AsyncClient(http_session=session, reconnection=False,
                                       websocket_extra_options={"max_msg_size": 0})
            frames = []
            ready = asyncio.Event()

            @sio.on("moves")
            async def receive(metadata, payload):
                frames.append((metadata, payload))
                if len(frames) == 4:
                    ready.set()
                return {"ok": True}

            await sio.connect("http://localhost", transports=["websocket"], auth={"token": record["token"]})
            try:
                reply = await sio.call("subscribe", "unknown", timeout=5)
                assert not reply["ok"]
                reply = await sio.call("subscribe", "moves", timeout=5)
                assert reply["ok"] and reply["instance_id"] == record["instance_id"]
                command("generate")
                await asyncio.wait_for(ready.wait(), timeout=15)
                assert [m["stage"] for m, _ in frames] == ["tile", "stitched", "final", "final"]
                assert [m["sequence"] for m, _ in frames] == [1, 2, 3, 4]
                assert len({m["job_id"] for m, _ in frames}) == 1
                for metadata, payload in frames[:3]:
                    assert metadata["pid"] == child.pid
                    assert metadata["rect"] == [0, 0, 3, 2]
                    assert isinstance(payload, bytes)
                    with Image.open(BytesIO(payload)) as decoded:
                        assert decoded.getpixel((0, 0)) == (11, 22, 33)
                assert len(frames[3][1]) > 4 * 1024 * 1024
                with Image.open(BytesIO(frames[3][1])) as decoded:
                    assert decoded.size == (1400, 1400)
                assert (await sio.call("unsubscribe", "moves", timeout=5))["ok"]
                command("generate")
                await asyncio.sleep(.25)
                assert len(frames) == 4
            finally:
                await sio.disconnect()

    try:
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            candidates = moves.discover(directory)
            if candidates:
                break
            assert child.poll() is None, child.stderr.read() if child.poll() is not None else ""
            time.sleep(.05)
        else:
            pytest.fail("IPC descriptor never appeared")
        asyncio.run(exchange(candidates[0]))
        command("quit")
        assert child.wait(timeout=10) == 0
        assert moves.discover(directory) == []
        if os.name != "nt":
            assert not Path(candidates[0]["endpoint"]).exists()
    finally:
        if child.poll() is None:
            child.kill()
        child.communicate(timeout=10)
        if scratch is not None:
            scratch.cleanup()
