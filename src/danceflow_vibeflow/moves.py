"""Process-local producer, system-discoverable Socket.IO bitmap transport.

Only a subscribed, authenticated peer receives pixels. No TCP listener, no disk
bitmap cache, no latent decoding, and no producer queue of unbounded frames.
"""
from __future__ import annotations

import asyncio
import atexit
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
from io import BytesIO
import json
import logging
import os
import re
from pathlib import Path
import secrets
import stat
import threading
import time
import uuid

from .temporary import allocate_file, ordinary_directory

log = logging.getLogger(__name__)
GROUP = "moves"
SCHEMA = 1
ACK_TIMEOUT = 5
MAX_SUBSCRIBERS = 8
ASSET_GROUP = "assets"
ASSET_EVENT = "asset"
CUE_GROUP = "cue"
PONDLE_GROUP = "pondles"
_PRODUCER = re.compile(r"[A-Za-z][A-Za-z0-9-]{0,31}\Z")
_job: ContextVar[tuple[str, str] | None] = ContextVar("rastermoves_bitmap_job", default=None)
_workflow: ContextVar[dict | None] = ContextVar("rastermoves_workflow", default=None)
_guard = threading.RLock()
_service = None
_failed = False
_named_services = {}
_named_failed = set()


def election_dir() -> Path:
    """Preserve the single tray lock and allow discovery of older producers."""
    if os.name == "nt":
        from platformdirs import user_data_dir
        return Path(user_data_dir("RasterMoves", appauthor=False)) / "ipc"
    return Path("/tmp") / f"rastermoves-{os.getuid()}"


def registry_dir() -> Path:
    """Account-wide producer directory, independent of job-specific TEMP/TMP."""
    if os.name != "nt":
        return election_dir()
    from platformdirs import user_data_dir
    parent = Path(user_data_dir(appname=None, appauthor=False)) / "Temp"
    if not parent.is_absolute() or (parent.exists() and not ordinary_directory(parent)):
        raise OSError("Expected an ordinary local profile Temp folder")
    return parent / "DanceFlow-IPC"


def producer_name(value: str) -> str:
    if not isinstance(value, str) or not _PRODUCER.fullmatch(value):
        raise ValueError("Invalid producer name")
    return value


def descriptor_stem(pid: int, producer: str = "RasterMoves") -> str:
    if type(pid) is not int or pid <= 0:
        raise ValueError("Expected a positive process ID")
    producer_name(producer)
    return str(pid) if producer == "RasterMoves" else f"{producer}-{pid}"


def endpoint(pid: int, directory: Path | None = None, *, producer: str = "RasterMoves") -> str:
    stem = descriptor_stem(pid, producer)
    if os.name == "nt":
        return rf"\\.\pipe\{producer}-{pid}"
    return str((directory or registry_dir()) / f"{stem}.sock")


def _private_directory(directory: Path) -> None:
    # The default Windows root is inside the user profile. Inherit that
    # account ACL; callers supplying an explicit path must keep it private.
    directory.mkdir(mode=0o777 if os.name == "nt" else 0o700, parents=True, exist_ok=True)
    info = directory.lstat()
    if not ordinary_directory(directory):
        raise OSError("RasterMoves IPC directory is not a real directory")
    if os.name != "nt" and (info.st_uid != os.getuid() or info.st_mode & 0o077):
        raise PermissionError("RasterMoves IPC directory must be owned by the current user (mode 0700)")


def discover(directory: Path | None = None) -> list[dict]:
    """Return candidate endpoints; clients must connect to verify liveness.

    Stale descriptors after a crash are harmless; do not trust a PID alone.
    Tokens must never be logged or copied into a report.
    """
    if directory is not None:
        return _discover_in(directory)
    # Upgraded trays can receive from pinned pre-migration producers. Do not
    # copy credentials, write legacy files, or merge an explicit test registry.
    current = registry_dir()
    legacy = election_dir()
    found = _discover_in(current)
    if current != legacy:
        try:
            found.extend(_discover_in(legacy))
        except OSError:
            pass  # Legacy storage may be inaccessible to restricted accounts.
    return found


def _discover_in(directory: Path) -> list[dict]:
    if not directory.exists():
        return []
    _private_directory(directory)
    found = []
    for path in sorted(directory.glob("*.json")):
        try:
            if path.is_symlink() or not path.is_file() or path.stat().st_size > 4096:
                continue
            item = json.loads(path.read_text(encoding="utf-8"))
            pid = item["pid"]
            producer = producer_name(item.get("producer", "RasterMoves"))
            if (item["schema"] == SCHEMA and path.stem == descriptor_stem(pid, producer) and
                    item["endpoint"] == endpoint(pid, directory, producer=producer) and
                    item["transport"] == ("named-pipe" if os.name == "nt" else "unix") and
                    isinstance(item["instance_id"], str) and bool(item["instance_id"]) and
                    isinstance(item["token"], str) and item["token"].isascii() and len(item["token"]) >= 32):
                found.append(item)
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return found


def _encode(bitmap):
    """Lossless PNG of the display bitmap; normalized float arrays become 8-bit.

    Convert floats in strips rather than allocating a second full float canvas.
    Do not mutate the producer's pixels or carry arbitrary EXIF/text metadata.
    """
    import numpy as np
    from PIL import Image

    owned = not isinstance(bitmap, Image.Image)
    if owned:
        array = np.asarray(bitmap)
        if array.ndim == 3 and array.shape[2] == 1:
            array = array[..., 0]
        if np.issubdtype(array.dtype, np.floating):
            pixels = np.empty(array.shape, dtype=np.uint8)
            for y in range(0, array.shape[0], 128):
                pixels[y:y + 128] = np.rint(np.clip(array[y:y + 128], 0, 1) * 255).astype(np.uint8)
            array = pixels
        if array.dtype != np.uint8:
            raise ValueError("Expected uint8 or normalized floating-point bitmap")
        image = Image.fromarray(array)
    else:
        image = bitmap
    original = image
    converted = None
    try:
        if image.mode not in {"L", "LA", "RGB", "RGBA"}:
            converted = image.convert("RGBA" if "A" in image.getbands() or "transparency" in image.info else "RGB")
            image = converted
        data = BytesIO()
        # Pillow consults image.info even without keyword arguments. Explicitly
        # suppress ICC/EXIF; bitmap viewers receive pixels, not source metadata.
        image.save(data, format="PNG", compress_level=1, icc_profile=None, exif=b"")
        return data.getvalue(), image.width, image.height, image.mode
    finally:
        if converted is not None:
            converted.close()
        if owned:
            # The initial fromarray image is independent of the caller.
            original.close()


class MovesService:
    """One dedicated asyncio thread; a single acknowledged frame in flight.

    All image producers serialize through a lock. Healthy subscribers receive
    each frame in order; non-acknowledging subscribers are disconnected.
    """
    def __init__(self, directory: Path | None = None, *, producer="RasterMoves"):
        self.producer = producer_name(producer)
        self.pid = os.getpid()
        self.instance_id = uuid.uuid4().hex
        self.directory = directory or registry_dir()
        self.path = endpoint(self.pid, self.directory, producer=self.producer)
        self.descriptor = self.directory / f"{descriptor_stem(self.pid, self.producer)}.json"
        self.token = secrets.token_urlsafe(32)
        self.ready = threading.Event()
        self.interested = threading.Event()
        self.asset_interested = threading.Event()
        self.cue_interested = threading.Event()
        self.pondle_interested = threading.Event()
        self.pondle_subscribers = set()
        self.lock = threading.Lock()
        self.sequence = 0
        self.error = None
        self.loop = None
        self.stop = None
        self.thread = threading.Thread(target=self._run, name="rastermoves-moves", daemon=True)
        self.started = False
        self.closed = False
        self.tray_monitor = None

    def start(self):
        self.thread.start()
        if not self.ready.wait(10):
            self.close()
            raise RuntimeError("RasterMoves IPC startup timed out")
        if self.error is not None:
            raise RuntimeError(f"RasterMoves IPC startup failed ({type(self.error).__name__})") from self.error
        return self

    def _run(self):
        loop = asyncio.ProactorEventLoop() if os.name == "nt" else asyncio.new_event_loop()
        self.loop = loop
        try:
            asyncio.set_event_loop(loop)
            loop.run_until_complete(self._serve())
        except Exception as exc:
            self.error = exc
            if self.started:
                log.warning("RasterMoves IPC stopped (%s)", type(exc).__name__)
        finally:
            self.interested.clear()
            self.asset_interested.clear()
            self.cue_interested.clear()
            self.pondle_interested.clear()
            self.ready.set()
            pending = asyncio.all_tasks(loop)
            for task in pending:
                task.cancel()
            if pending:
                loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            loop.close()

    async def _serve(self):
        from aiohttp import web
        import socketio

        _private_directory(self.directory)
        self.stop = asyncio.Event()
        self.sio = socketio.AsyncServer(async_mode="aiohttp", transports=["websocket"],
                                        max_http_buffer_size=16384)
        self.subscribers = set()
        self.asset_subscribers = set()
        self.cue_subscribers = set()

        @self.sio.event
        async def connect(sid, environ, auth):
            supplied = auth.get("token") if isinstance(auth, dict) else None
            return (isinstance(supplied, str) and supplied.isascii() and
                    secrets.compare_digest(supplied, self.token))

        @self.sio.event
        async def subscribe(sid, group):
            if group not in self._groups():
                return {"ok": False, "error": "unknown group"}
            members, interested = self._group(group)
            if sid not in members and len(members) >= MAX_SUBSCRIBERS:
                return {"ok": False, "error": "subscriber limit"}
            await self.sio.enter_room(sid, group)
            members.add(sid)
            interested.set()
            return {"ok": True, "schema": SCHEMA, "instance_id": self.instance_id}

        @self.sio.event
        async def unsubscribe(sid, group):
            if group not in self._groups():
                return {"ok": False}
            await self.sio.leave_room(sid, group)
            members, interested = self._group(group)
            members.discard(sid)
            if not members:
                interested.clear()
            return {"ok": True}

        @self.sio.event
        async def disconnect(sid, reason=None):
            self._forget(sid)

        app = web.Application(client_max_size=16384)
        self.sio.attach(app)
        runner = web.AppRunner(app, access_log=None, shutdown_timeout=1)
        site = None
        published = bound = False
        try:
            await runner.setup()
            if os.name == "nt":
                site = web.NamedPipeSite(runner, self.path)
            else:
                socket_path = Path(self.path)
                if socket_path.exists() or socket_path.is_symlink():
                    info = socket_path.lstat()
                    if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.getuid():
                        raise OSError("Refusing to replace an unexpected IPC path")
                    socket_path.unlink()  # same PID cannot have another live process
                site = web.UnixSite(runner, self.path)
            await site.start()
            bound = True
            if os.name != "nt":
                os.chmod(self.path, 0o600)
            record = {"schema": SCHEMA, "pid": self.pid, "instance_id": self.instance_id,
                      "endpoint": self.path, "transport": "named-pipe" if os.name == "nt" else "unix",
                      "token": self.token, "started_ns": time.time_ns(),
                      "producer": self.producer, "capabilities": list(self._groups())}
            fd, scratch = allocate_file(self.directory, prefix=".producer-", suffix=".tmp")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as stream:
                    json.dump(record, stream)
                os.replace(scratch, self.descriptor)
            finally:
                scratch.unlink(missing_ok=True)
            published = self.started = True
            self.ready.set()
            if not self.closed:
                await self.stop.wait()
        finally:
            self.interested.clear()
            self.asset_interested.clear()
            self.cue_interested.clear()
            self.pondle_interested.clear()
            if published:
                self.descriptor.unlink(missing_ok=True)
            try:
                await self.sio.shutdown()
            finally:
                try:
                    await runner.cleanup()
                finally:
                    if bound and os.name != "nt":
                        Path(self.path).unlink(missing_ok=True)

    def _groups(self):
        base = (GROUP, ASSET_GROUP, CUE_GROUP)
        return (*base, PONDLE_GROUP) if self.producer == "Potbot" else base

    def _group(self, group):
        if group == PONDLE_GROUP:
            return self.pondle_subscribers, self.pondle_interested
        if group == ASSET_GROUP:
            return self.asset_subscribers, self.asset_interested
        if group == CUE_GROUP:
            return self.cue_subscribers, self.cue_interested
        return self.subscribers, self.interested

    def _forget(self, sid):
        for group in self._groups():
            members, interested = self._group(group)
            members.discard(sid)
            if not members:
                interested.clear()

    async def asset_peers(self):
        return tuple(self.asset_subscribers)

    async def send_asset(self, peers, metadata, payload):
        # The membership snapshot is fixed for the whole transfer. A late
        # subscriber must never receive a suffix without its begin envelope.
        async def send_one(sid):
            if sid not in self.asset_subscribers:
                return None
            try:
                ack = await self.sio.call(ASSET_EVENT, (metadata, payload), to=sid, timeout=ACK_TIMEOUT)
                if isinstance(ack, dict) and ack.get("ok") is True:
                    return sid
            except Exception:
                pass
            self._forget(sid)
            try:
                await self.sio.disconnect(sid)
            except Exception:
                pass
            return None
        return tuple(sid for sid in await asyncio.gather(*(send_one(s) for s in peers)) if sid is not None)

    def publish_file(self, path, *, kind="file", stage="final", name=None):
        """Transfer a completed file in bounded acknowledged binary chunks."""
        from .asset_stream import publish_file
        return publish_file(self, path, kind=kind, stage=stage, name=name)

    def publish_bytes(self, data, *, name, kind="data", stage="final", media_type=None):
        """Publish an already-generated in-memory binary asset."""
        from .asset_stream import publish_bytes
        return publish_bytes(self, data, name=name, kind=kind, stage=stage, media_type=media_type)

    async def _send(self, metadata, payload):
        async def send_one(sid):
            try:
                # The acknowledgement is flow control, not a processing result.
                await self.sio.call(GROUP, (metadata, payload), to=sid, timeout=ACK_TIMEOUT)
            except Exception:
                self._forget(sid)
                await self.sio.disconnect(sid)
        await asyncio.gather(*(send_one(sid) for sid in tuple(self.subscribers)), return_exceptions=True)

    def publish(self, bitmap, stage: str, **fields):
        if not self.interested.is_set() or self.closed or os.getpid() != self.pid:
            return
        # A producer invoked in our server thread must not wait on its own loop.
        if threading.current_thread() is self.thread:
            return
        with self.lock:
            if not self.interested.is_set() or self.closed:
                return
            future = None
            try:
                payload, width, height, mode = _encode(bitmap)
                self.sequence += 1
                job_id, operation = _job.get() or (uuid.uuid4().hex, "bitmap")
                workflow = _workflow.get()
                if workflow is not None:
                    fields = {**fields, "workflow": workflow}
                metadata = {**fields, "schema": SCHEMA, "pid": self.pid, "instance_id": self.instance_id,
                            "job_id": job_id, "operation": operation, "sequence": self.sequence,
                            "producer": self.producer,
                            "timestamp_ns": time.time_ns(), "stage": stage, "encoding": "png",
                            "width": width, "height": height, "mode": mode}
                metadata.setdefault("canvas", [width, height])
                metadata.setdefault("rect", [0, 0, width, height])
                future = asyncio.run_coroutine_threadsafe(self._send(metadata, payload), self.loop)
                future.result(timeout=ACK_TIMEOUT + 3)
            except Exception as exc:
                if future is not None:
                    future.cancel()
                log.warning("RasterMoves bitmap publication failed (%s)", type(exc).__name__)

    async def _send_cue(self, metadata):
        async def send_one(sid):
            try:
                ack = await self.sio.call(CUE_GROUP, metadata, to=sid, timeout=ACK_TIMEOUT)
                if not isinstance(ack, dict) or ack.get("ok") is not True:
                    log.warning("CUE not acknowledged by subscriber")
            except Exception:
                self._forget(sid)
                await self.sio.disconnect(sid)
        await asyncio.gather(*(send_one(sid) for sid in tuple(self.cue_subscribers)), return_exceptions=True)

    def publish_cue(self, content):
        """Send validated discovery data; called by the bounded CUE dispatcher."""
        if (not self.cue_interested.is_set() or self.closed or os.getpid() != self.pid
                or threading.current_thread() is self.thread):
            return
        if content["producer"] != self.producer:
            raise ValueError("Mismatched CUE producer")
        with self.lock:  # serialize with bitmap sends on the shared Socket.IO connection
            if not self.cue_interested.is_set() or self.closed:
                return
            self.sequence += 1
            metadata = {**content, "schema": SCHEMA, "pid": self.pid,
                        "instance_id": self.instance_id, "sequence": self.sequence,
                        "timestamp_ns": time.time_ns()}
            future = None
            try:
                future = asyncio.run_coroutine_threadsafe(self._send_cue(metadata), self.loop)
                future.result(timeout=ACK_TIMEOUT + 3)
            except Exception as exc:
                if future is not None:
                    future.cancel()
                log.warning("CUE publication failed (%s)", type(exc).__name__)

    async def _send_pondle(self, metadata):
        async def send_one(sid):
            try:
                ack = await self.sio.call(PONDLE_GROUP, metadata, to=sid, timeout=ACK_TIMEOUT)
                if not isinstance(ack, dict) or ack.get("ok") is not True:
                    log.warning("Pondle not acknowledged by subscriber")
            except Exception:
                self._forget(sid)
                await self.sio.disconnect(sid)
        await asyncio.gather(*(send_one(sid) for sid in tuple(self.pondle_subscribers)), return_exceptions=True)

    def publish_pondle(self, content):
        if (self.producer != "Potbot" or not self.pondle_interested.is_set() or self.closed
                or os.getpid() != self.pid or threading.current_thread() is self.thread):
            return
        from .pondles import checked_content
        content = checked_content(content)
        with self.lock:
            if not self.pondle_interested.is_set() or self.closed:
                return
            self.sequence += 1
            metadata = {**content, "schema": SCHEMA, "pid": self.pid, "instance_id": self.instance_id,
                        "sequence": self.sequence, "timestamp_ns": time.time_ns()}
            future = None
            try:
                future = asyncio.run_coroutine_threadsafe(self._send_pondle(metadata), self.loop)
                future.result(timeout=ACK_TIMEOUT + 3)
            except Exception as exc:
                if future is not None:
                    future.cancel()
                log.warning("Pondle publication failed (%s)", type(exc).__name__)

    def close(self):
        if os.getpid() != self.pid:
            return
        self.closed = True
        if self.tray_monitor is not None:
            self.tray_monitor.close()
        self.interested.clear()
        self.asset_interested.clear()
        self.cue_interested.clear()
        self.pondle_interested.clear()
        if self.loop is not None and not self.loop.is_closed() and self.stop is not None:
            try:
                self.loop.call_soon_threadsafe(self.stop.set)
            except RuntimeError:
                pass
        if self.thread.is_alive() and threading.current_thread() is not self.thread:
            self.thread.join(timeout=4)


def ensure_service(*, producer="RasterMoves") -> MovesService | None:
    """One independently discoverable endpoint per producer name and PID.

    Legacy RasterMoves callers still use the original singleton and endpoint.
    FrameRudiments can share a Python process and workflow context without
    sharing its socket, sequence counter or producer identity.
    """
    global _service, _failed
    producer = producer_name(producer)
    legacy = producer == "RasterMoves"
    with _guard:
        existing = _service if legacy else _named_services.get(producer)
        if existing is not None:
            return existing
        if (_failed if legacy else producer in _named_failed):
            return None
        try:
            service = (MovesService() if legacy else MovesService(producer=producer)).start()
            if legacy:
                _service = service
            else:
                _named_services[producer] = service
            # All producers still use the same account-wide tray election.
            if os.environ.get("VIBEFLOW_AUTOSTART") != "0" and os.environ.get("RASTERMOVES_TRAY_AUTOSTART") != "0":
                try:
                    from .moves_supervisor import TrayMonitor
                    directory = election_dir() if service.directory == registry_dir() else service.directory
                    service.tray_monitor = TrayMonitor(directory).start()
                except Exception as exc:
                    log.warning("Tray supervision unavailable (%s); production continues", type(exc).__name__)
            return service
        except Exception as exc:
            if legacy:
                _failed = True
            else:
                _named_failed.add(producer)
            cause = exc.__cause__ or exc
            log.warning("%s IPC startup failed (%s). Check producer folder and local transport access.",
                        producer, type(cause).__name__)
            return None


def bitmap_job(operation: str, *, producer="RasterMoves"):
    """Nested bitmap operations share a job ID; GUI worker threads do not."""
    def decorate(function):
        @wraps(function)
        def wrapped(*args, **kwargs):
            if producer == "RasterMoves":
                ensure_service()
            else:
                ensure_service(producer=producer)
            if _job.get() is not None:
                return function(*args, **kwargs)
            token = _job.set((uuid.uuid4().hex, operation))
            try:
                return function(*args, **kwargs)
            finally:
                _job.reset(token)
        return wrapped
    return decorate


@contextmanager
def workflow_scope(workflow_id, node_id, *, label, title, kind="image", parents=(),
                   zoom=None, world_xywh=None, producer="RasterMoves"):
    """Attach a logical image node to every nested RasterMoves operation.

    Each nested bitmap job retains its independent job/pass ID. Direct workflow
    producers can publish their registered fragments and authoritative output
    with workflow_role="fragment", "output" or "cached". No model imports here.
    """
    from .moves_workflow import checked_workflow
    info = checked_workflow(dict(schema=1, id=workflow_id, node=node_id, label=label,
                                 title=title, kind=kind, parents=parents, zoom=zoom,
                                 world_xywh=world_xywh))
    if info is None:
        raise ValueError("Invalid RasterMoves workflow registration")
    if producer == "RasterMoves":
        ensure_service()
    else:
        ensure_service(producer=producer)
    token = _workflow.set(info)
    try:
        yield
    finally:
        _workflow.reset(token)


def current_service(producer="RasterMoves"):
    return _service if producer == "RasterMoves" else _named_services.get(producer)


def has_subscribers(*, producer="RasterMoves", assets=False) -> bool:
    """True when a live client wants this channel (not a delivery guarantee)."""
    service = current_service(producer)
    return bool(service is not None and not service.closed and
                (service.asset_interested if assets else service.interested).is_set())


def publish_bitmap(bitmap, stage: str, *, producer="RasterMoves", **fields):
    # A no-subscriber hot path does not encode, copy or synchronize a GPU.
    service = current_service(producer)
    if service is not None:
        service.publish(bitmap, stage, **fields)


def publish_file(path, *, producer="RasterMoves", kind="file", stage="final", name=None):
    service = current_service(producer)
    return bool(service and service.publish_file(path, kind=kind, stage=stage, name=name))


def publish_bytes(data, *, name, producer="RasterMoves", kind="data", stage="final", media_type=None):
    service = current_service(producer)
    return bool(service and service.publish_bytes(data, name=name, kind=kind, stage=stage, media_type=media_type))


def _close_services():
    # At interpreter exit, CUE's later-registered bounded drain runs first.
    services = tuple(_named_services.values()) + ((_service,) if _service is not None else ())
    for service in services:
        service.close()


atexit.register(_close_services)


def _after_fork():
    global _guard, _service, _failed, _named_services, _named_failed
    _guard = threading.RLock()
    _service = None
    _failed = False
    _named_services = {}
    _named_failed = set()
    _job.set(None)
    _workflow.set(None)


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_after_fork)
