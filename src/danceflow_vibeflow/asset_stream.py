"""Bounded, authenticated file transfers over the VibeFlow assets group.

Never use supplied names as paths, execute attachments or read producer paths
on the receiving side. The old bitmap channel is unchanged.
"""
from __future__ import annotations

import asyncio
from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import io
import json
import logging
import mimetypes
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import threading
import time
from uuid import uuid4

from .moves import ACK_TIMEOUT, _job, _workflow, _private_directory, producer_name
from .moves_workflow import checked_workflow
from .temporary import allocate_file

log = logging.getLogger(__name__)
ASSET_SCHEMA = 1
CHUNK_SIZE = 4 * 1024 * 1024
MAX_ASSET_BYTES = 64 * 1024**3
_ID = re.compile(r"[0-9a-f]{32}\Z")
_SHA = re.compile(r"[0-9a-f]{64}\Z")
# Recognizable non-executable archive types. Every other format is archived
# byte-for-byte as .bin, with its original filename in the database.
_EXTENSIONS = frozenset(".png .jpg .jpeg .webp .gif .bmp .tif .tiff .exr .hdr .svg .wav .flac .mp3 .ogg .m4a .aiff .mp4 .mkv .webm .mov .avi .json .jsonl .csv .txt .srt .vtt .mid .midi .otio .otioz .usd .usda .usdc .usdz .obj .gltf .glb .npy .npz .zip .tar .gz .pdf .xml .yaml .yml .bin".split())


def _label(value, limit):
    if not isinstance(value, str) or not value or len(value) > limit or any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise ValueError("Invalid asset label")
    return value


def _name(value):
    value = _label(value, 255)
    if value in {".", ".."} or any(c in value for c in "/\\:\0"):
        raise ValueError("Asset name must be a basename")
    return value


def _id(value):
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise ValueError("Invalid asset identity")
    return value


def _size(value, maximum=MAX_ASSET_BYTES):
    if type(value) is not int or not 0 <= value <= maximum:
        raise ValueError("Invalid asset size or offset")
    return value


def _mime(name):
    return mimetypes.guess_type(name)[0] or "application/octet-stream"


def _active(service):
    return (service.asset_interested.is_set() and not service.closed and
            os.getpid() == service.pid and threading.current_thread() is not service.thread)


def _await(service, coroutine):
    future = asyncio.run_coroutine_threadsafe(coroutine, service.loop)
    try:
        return future.result(timeout=ACK_TIMEOUT + 3)
    except BaseException:
        future.cancel()
        raise


def _transfer(service, reader, total, *, name, kind, stage, media_type=None, unchanged=lambda: True):
    """Send begin / contiguous chunks / commit, with fixed subscriber membership."""
    if not _active(service):
        return False
    peers = ()
    base = None
    with service.lock:
        if not _active(service):
            return False
        try:
            name, total = _name(name), _size(total)
            kind, stage = _label(kind, 80), _label(stage, 80)
            media_type = _label(media_type or _mime(name), 160)
            peers = _await(service, service.asset_peers())
            if not peers:
                return False
            service.sequence += 1
            job, operation = _job.get() or (uuid4().hex, "asset")
            base = {"asset_schema": ASSET_SCHEMA, "producer": service.producer, "pid": service.pid,
                    "instance_id": service.instance_id, "asset_id": uuid4().hex,
                    "sequence": service.sequence, "job_id": job, "operation": operation,
                    "timestamp_ns": time.time_ns()}
            begin = {**base, "part": "begin", "name": name, "size_bytes": total,
                     "kind": kind, "stage": stage, "media_type": media_type}
            if _workflow.get() is not None:
                begin["workflow"] = _workflow.get()
            peers = _await(service, service.send_asset(peers, begin, b""))
            digest = hashlib.sha256()
            offset = 0
            while peers and offset < total:
                block = reader.read(min(CHUNK_SIZE, total - offset))
                if not block:
                    raise OSError("Asset truncated during transfer")
                digest.update(block)
                peers = _await(service, service.send_asset(peers, {**base, "part": "chunk", "offset": offset}, block))
                offset += len(block)
            if not peers:
                return False
            if reader.read(1) or not unchanged():
                raise OSError("Asset changed during transfer")
            peers = _await(service, service.send_asset(peers, {**base, "part": "end", "size_bytes": total,
                                                               "sha256": digest.hexdigest()}, b""))
            return bool(peers)
        except Exception as exc:
            if base and peers:
                try:
                    _await(service, service.send_asset(peers, {**base, "part": "abort"}, b""))
                except Exception:
                    pass
            log.warning("%s asset publication failed (%s)", service.producer, type(exc).__name__)
            return False


def publish_file(service, path, *, kind, stage, name=None):
    # No path access at all when there is no asset subscriber.
    if not _active(service):
        return False
    try:
        path = Path(path)
        before = path.lstat()
        if not stat.S_ISREG(before.st_mode) or path.is_symlink():
            raise ValueError("Only completed regular files can be published")
        def identity(s):
            return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns
        with path.open("rb") as stream:
            if identity(os.fstat(stream.fileno())) != identity(before):
                raise OSError("Asset replaced before transfer")
            return _transfer(service, stream, before.st_size, name=name or path.name, kind=kind, stage=stage,
                             unchanged=lambda: identity(os.fstat(stream.fileno())) == identity(before)
                             and identity(path.lstat()) == identity(before))
    except Exception as exc:
        log.warning("%s file publication failed (%s)", service.producer, type(exc).__name__)
        return False


def publish_bytes(service, data, *, name, kind, stage, media_type=None):
    if not _active(service):
        return False
    if not isinstance(data, bytes):
        raise TypeError("An in-memory asset must be immutable bytes")
    # BytesIO uses bounded reads; the input bytes already exist in memory.
    with io.BytesIO(data) as stream:
        return _transfer(service, stream, len(data), name=name, kind=kind, stage=stage, media_type=media_type)


@dataclass(frozen=True)
class Asset:
    id: int
    received_ns: int
    metadata: dict
    path: Path
    size_bytes: int


class AssetArchive:
    """An additive history table; existing PNG history and image trees are untouched."""
    def __init__(self, root):
        self.root = Path(root)
        self.files = self.root / "assets"
        _private_directory(self.files)
        self.db = self.root / "assets.sqlite3"
        if self.db.is_symlink():
            raise OSError("Asset database must be a regular local database")
        with self.connection() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("""CREATE TABLE IF NOT EXISTS assets (
                id INTEGER PRIMARY KEY AUTOINCREMENT, received_ns INTEGER NOT NULL,
                instance_id TEXT NOT NULL, asset_id TEXT NOT NULL,
                metadata TEXT NOT NULL, relative_path TEXT NOT NULL, size_bytes INTEGER NOT NULL,
                UNIQUE(instance_id, asset_id))""")
        if os.name != "nt":
            self.db.chmod(0o600)

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.db, timeout=5)
        try:
            with db:
                yield db
        finally:
            db.close()

    def _record(self, row):
        return Asset(row[0], row[1], json.loads(row[2]), self.root / row[3], row[4])

    def recent(self, *, before=None, limit=100):
        limit = max(1, min(int(limit), 500))
        with self.connection() as db:
            rows = db.execute("SELECT id,received_ns,metadata,relative_path,size_bytes FROM assets " +
                              ("WHERE id < ? " if before is not None else "") + "ORDER BY id DESC LIMIT ?",
                              (before, limit) if before is not None else (limit,)).fetchall()
        return [self._record(row) for row in rows]

    def latest_id(self):
        with self.connection() as db:
            return db.execute("SELECT COALESCE(MAX(id),0) FROM assets").fetchone()[0]

    def get(self, asset_id):
        with self.connection() as db:
            row = db.execute("SELECT id,received_ns,metadata,relative_path,size_bytes FROM assets WHERE id=?",
                             (asset_id,)).fetchone()
        return self._record(row) if row else None

    def commit(self, metadata, scratch):
        folder = self.files / metadata["instance_id"]
        suffix = Path(metadata["name"]).suffix.lower()
        path = folder / (metadata["asset_id"] + (suffix if suffix in _EXTENSIONS else ".bin"))
        received = time.time_ns()
        # A duplicate complete transfer must not overwrite a prior archived file.
        with self.connection() as db:
            if db.execute("SELECT 1 FROM assets WHERE instance_id=? AND asset_id=?",
                          (metadata["instance_id"], metadata["asset_id"])).fetchone() or path.exists():
                raise ValueError("Duplicate asset identity")
            os.replace(scratch, path)
            try:
                cursor = db.execute("INSERT INTO assets(received_ns,instance_id,asset_id,metadata,relative_path,size_bytes) "
                                    "VALUES (?,?,?,?,?,?)", (received, metadata["instance_id"], metadata["asset_id"],
                                    json.dumps(metadata, allow_nan=False), path.relative_to(self.root).as_posix(),
                                    metadata["size_bytes"]))
                db.commit()
            except Exception:
                path.unlink(missing_ok=True)
                raise
        return Asset(cursor.lastrowid, received, metadata, path, metadata["size_bytes"])


class AssetReceiver:
    """One active transfer per authenticated connection, cleaned on disconnect."""
    def __init__(self, archive, record):
        self.archive, self.record = archive, record
        self.lock = threading.RLock()
        self.metadata = None
        self.stream = self.scratch = None
        self.offset = 0
        self.digest = None
        self.closed = False

    def _identity(self, m):
        if not isinstance(m, dict) or m.get("asset_schema") != ASSET_SCHEMA:
            raise ValueError("Unsupported asset envelope")
        instance = _id(m.get("instance_id"))
        asset = _id(m.get("asset_id"))
        producer = producer_name(m.get("producer"))
        if (instance != self.record["instance_id"] or m.get("pid") != self.record["pid"] or
                producer != self.record.get("producer", "RasterMoves")):
            raise ValueError("Wrong asset producer")
        for k in ("pid", "sequence", "timestamp_ns"):
            if not _size(m.get(k), 2**63 - 1):
                raise ValueError("Invalid asset identity")
        return {"asset_schema": ASSET_SCHEMA, "instance_id": instance, "asset_id": asset, "producer": producer,
                **{k: m[k] for k in ("pid", "sequence", "timestamp_ns")},
                "job_id": _label(m.get("job_id"), 512), "operation": _label(m.get("operation"), 512)}

    def _reset(self):
        try:
            if self.stream is not None:
                self.stream.close()
        finally:
            if self.scratch is not None:
                self.scratch.unlink(missing_ok=True)
            self.stream = self.scratch = self.metadata = self.digest = None
            self.offset = 0

    def close(self):
        with self.lock:
            self.closed = True
            self._reset()

    def receive(self, metadata, payload):
        with self.lock:
            if self.closed:
                raise ValueError("Asset connection closed")
            try:
                return self._receive(metadata, payload)
            except BaseException:
                self._reset()
                raise

    def _receive(self, m, payload):
        base = self._identity(m)
        if type(payload) is not bytes or len(payload) > CHUNK_SIZE:
            raise ValueError("Asset packet exceeds binary chunk limit")
        part = m.get("part")
        if part == "begin":
            if self.metadata is not None or payload:
                raise ValueError("Overlapping asset transfer")
            size = _size(m.get("size_bytes"))
            if size > shutil.disk_usage(self.archive.files).free:
                raise OSError("Insufficient archive disk space")
            clean = {**base, "name": _name(m.get("name")), "size_bytes": size,
                     **{k: _label(m.get(k), 160) for k in ("media_type", "kind", "stage")}}
            workflow = checked_workflow(m.get("workflow"))
            if workflow:
                clean["workflow"] = workflow
            folder = self.archive.files / clean["instance_id"]
            _private_directory(folder)
            fd, self.scratch = allocate_file(folder, prefix=".asset-", suffix=".part")
            self.stream = os.fdopen(fd, "wb")
            self.metadata, self.offset, self.digest = clean, 0, hashlib.sha256()
            return None
        if self.metadata is None or any(self.metadata[k] != v for k, v in base.items()):
            raise ValueError("Unexpected asset packet")
        if part == "chunk":
            if (not payload or _size(m.get("offset")) != self.offset or
                    self.offset + len(payload) > self.metadata["size_bytes"]):
                raise ValueError("Asset chunk offset or length mismatch")
            self.stream.write(payload)
            self.digest.update(payload)
            self.offset += len(payload)
        elif part == "end":
            sha = m.get("sha256")
            if (payload or not isinstance(sha, str) or not _SHA.fullmatch(sha) or
                    _size(m.get("size_bytes")) != self.offset or self.offset != self.metadata["size_bytes"] or
                    sha != self.digest.hexdigest()):
                raise ValueError("Asset length or SHA-256 mismatch")
            self.stream.flush()
            os.fsync(self.stream.fileno())
            self.stream.close()
            self.stream = None
            result = self.archive.commit({**self.metadata, "sha256": sha}, self.scratch)
            self._reset()
            return result
        elif part == "abort" and not payload:
            self._reset()
        else:
            raise ValueError("Unknown asset packet")
        return None
