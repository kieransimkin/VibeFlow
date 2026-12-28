"""Bounded, best-effort, local CUE discoveries, independent of bitmap streams."""
from __future__ import annotations

import atexit
import base64
import binascii
from io import BytesIO
import math
import struct
import json
import logging
import os
import queue
import re
import threading
import time

from . import moves
from .progress import checked_progress

GROUP = moves.CUE_GROUP
MAX_BYTES = 12288
MAX_FACE_BYTES = 64 * 1024
MAX_FACE_DIMENSIONS = 4096
MAX_FACE_PREVIEW = 12 * 1024
FACE_KINDS = {"face.detected", "face.cluster"}
MAX_QUEUE = 512
log = logging.getLogger(__name__)
_LABEL = re.compile(r"[a-z][a-z0-9_.-]{0,63}\Z")
EVIDENCE = {"measurement", "interpretation", "metadata", "cached"}


def _checked_base64(value, limit):
    if not isinstance(value, str) or len(value) > 4 * ((limit + 2) // 3):
        raise ValueError("Invalid CUE binary length")
    try:
        data = base64.b64decode(value, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise ValueError("Invalid CUE base64") from exc
    if len(data) > limit or base64.b64encode(data).decode("ascii") != value:
        raise ValueError("Invalid CUE binary encoding")
    return data


def decode_face_embedding(value):
    """Decode the exact finite sample/centroid vector, not a face identity."""
    if (not isinstance(value, dict) or set(value) != {"encoding", "dimensions", "model", "role", "data"}
            or value["encoding"] != "f64le-base64"
            or type(value["dimensions"]) is not int or not 0 < value["dimensions"] <= MAX_FACE_DIMENSIONS
            or not isinstance(value["model"], str) or not 0 < len(value["model"]) <= 120
            or value["role"] not in ("sample", "centroid")):
        raise ValueError("Invalid face embedding metadata")
    size = value["dimensions"] * 8
    data = _checked_base64(value["data"], size)
    if len(data) != size:
        raise ValueError("Invalid face embedding length")
    vector = struct.unpack(f"<{value['dimensions']}d", data)
    if not all(math.isfinite(v) for v in vector):
        raise ValueError("Non-finite face embedding")
    return vector


def decode_face_preview(value):
    """Validate a small JPEG before it can enter history or Qt's image decoder."""
    from PIL import Image
    if (not isinstance(value, dict) or set(value) != {"mime_type", "width", "height", "data"}
            or value["mime_type"] != "image/jpeg"
            or not all(type(value[k]) is int and 0 < value[k] <= 192 for k in ("width", "height"))):
        raise ValueError("Invalid face preview metadata")
    data = _checked_base64(value["data"], MAX_FACE_PREVIEW)
    try:
        with Image.open(BytesIO(data), formats=["JPEG"]) as image:
            if image.format != "JPEG" or image.size != (value["width"], value["height"]):
                raise ValueError("Invalid face preview dimensions")
            image.load()
    except (OSError, Image.DecompressionBombError) as exc:
        raise ValueError("Invalid face preview JPEG") from exc
    return data


def checked_content(value):
    """Bound and snapshot JSON before crossing threads; reject unknown fields."""
    if not isinstance(value, dict) or set(value) != {"producer", "kind", "subject", "evidence", "summary", "details"}:
        raise ValueError("Invalid CUE content fields")
    moves.producer_name(value["producer"])
    for key, limit in (("subject", 1024), ("summary", 1024)):
        if not isinstance(value[key], str) or not value[key] or len(value[key]) > limit:
            raise ValueError("Invalid CUE text")
    if not isinstance(value["kind"], str) or not _LABEL.fullmatch(value["kind"]):
        raise ValueError("Invalid CUE kind")
    if not isinstance(value["evidence"], str) or value["evidence"] not in EVIDENCE or not isinstance(value["details"], dict):
        raise ValueError("Invalid CUE evidence or details")
    try:
        encoded = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
        face = value["kind"] in FACE_KINDS
        if len(encoded) > (MAX_FACE_BYTES if face else MAX_BYTES):
            raise ValueError("CUE exceeds size limit")
        details = value["details"]
        if "progress" in details:
            checked_progress(details["progress"])
        if "face_embedding" in details:
            if not face:
                raise ValueError("Face embedding on non-face CUE")
            decode_face_embedding(details["face_embedding"])
            expected_role = "sample" if value["kind"] == "face.detected" else "centroid"
            if details["face_embedding"]["role"] != expected_role:
                raise ValueError("Wrong face embedding role")
        if "face_preview" in details:
            if not face:
                raise ValueError("Face preview on non-face CUE")
            decode_face_preview(details["face_preview"])
        # Face data alone gets the larger budget; ordinary metadata stays bounded.
        if face:
            small = {**value, "details": {k: v for k, v in details.items()
                     if k not in {"face_embedding", "face_preview"}}}
            if len(json.dumps(small, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")) > MAX_BYTES:
                raise ValueError("Face CUE metadata exceeds size limit")
        return json.loads(encoded)
    except (TypeError, RecursionError, OverflowError, UnicodeError) as exc:
        raise ValueError("Invalid CUE JSON") from exc


def validated_cue(record, event):
    if not isinstance(event, dict) or set(event) != {"schema", "pid", "instance_id", "sequence", "timestamp_ns", "producer", "kind", "subject", "evidence", "summary", "details"}:
        raise ValueError("Invalid CUE envelope")
    if (type(event["schema"]) is not int or event["schema"] != moves.SCHEMA
            or event["pid"] != record["pid"] or event["instance_id"] != record["instance_id"]
            or event["producer"] != record.get("producer", "RasterMoves")
            or not isinstance(event["instance_id"], str) or not re.fullmatch(r"[0-9a-f]{32}", event["instance_id"])
            or not all(type(event[k]) is int and 0 < event[k] < 2**63 for k in ("pid", "sequence", "timestamp_ns"))):
        raise ValueError("Mismatched CUE identity or schema")
    content = checked_content({k: event[k] for k in ("producer", "kind", "subject", "evidence", "summary", "details")})
    return {**content, **{k: event[k] for k in ("schema", "pid", "instance_id", "sequence", "timestamp_ns")}}


_queue = queue.Queue(maxsize=MAX_QUEUE)
_guard = threading.Lock()
_worker = None
_dropped = 0


def _dispatch():
    started = set()
    while True:
        event = _queue.get()
        try:
            service = moves.ensure_service(producer=event["producer"])
            if service is not None:
                # Give a newly started tray time to discover the first producer.
                if service.instance_id not in started:
                    service.cue_interested.wait(8)
                    started.add(service.instance_id)
                service.publish_cue(event)
        except Exception as exc:
            log.warning("CUE dispatch unavailable (%s)", type(exc).__name__)
        finally:
            _queue.task_done()


def publish_cue(*, producer, kind, subject, evidence, summary, details=None, progress=None):
    """Queue one discovery, never wait for IPC/model work; False means dropped/disabled.

    No replay or delivery guarantee. A full queue drops the newest event, leaving
    producer work unaffected; the receiver archives only acknowledged events.
    """
    global _worker, _dropped
    if os.environ.get("VIBEFLOW_CUES") == "0":
        return False
    if progress is not None:
        if details is not None and (not isinstance(details, dict) or "progress" in details):
            raise ValueError("CUE progress must be supplied once")
        details = {**(details or {}), "progress": checked_progress(progress)}
    event = checked_content(dict(producer=producer, kind=kind, subject=subject,
                                 evidence=evidence, summary=summary, details={} if details is None else details))
    with _guard:
        try:
            _queue.put_nowait(event)
        except queue.Full:
            _dropped += 1
            if _dropped == 1 or _dropped % 512 == 0:
                log.warning("CUE queue full; %s discoveries dropped", _dropped)
            return False
        if _worker is None or not _worker.is_alive():
            _worker = threading.Thread(target=_dispatch, name="vibeflow-cues", daemon=True)
            _worker.start()
    return True


def flush_cues(timeout=3):
    """Bounded drain for short CLI processes; not a remote receipt guarantee."""
    end = time.monotonic() + max(0, timeout)
    while _queue.unfinished_tasks and time.monotonic() < end:
        time.sleep(.02)
    return not _queue.unfinished_tasks


atexit.register(flush_cues)


def _after_fork():
    global _queue, _guard, _worker, _dropped
    _queue = queue.Queue(maxsize=MAX_QUEUE)
    _guard = threading.Lock()
    _worker = None
    _dropped = 0


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_after_fork)
