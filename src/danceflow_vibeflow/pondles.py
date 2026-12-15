"""Completed Potbot reasoning results, independently of CUEs and bitmap assets."""
from __future__ import annotations

import atexit
import json
import logging
import os
import queue
import re
import threading
import time

from . import moves

GROUP = moves.PONDLE_GROUP
MAX_TEXT_BYTES = 32 * 1024
MAX_EVENT_BYTES = 256 * 1024
MAX_QUEUE = 128
_HEX = re.compile(r"[0-9a-f]{32}\Z")
_CONTENT = frozenset(("producer", "kind", "result_id", "model", "provider", "role",
                      "completed_ns", "text", "truncated", "usage", "source"))
_ENVELOPE = frozenset(("schema", "pid", "instance_id", "sequence", "timestamp_ns"))
REASONING_ROLES = frozenset(("reasoning", "hypothesis_generator", "critic", "investigator",
                             "steering_evaluator", "synthesizer"))
_USAGE = frozenset(("input_tokens", "output_tokens", "total_tokens", "reasoning_tokens"))
log = logging.getLogger(__name__)


def checked_content(value):
    """Strict, bounded result data, never executable instructions or authority."""
    if not isinstance(value, dict) or set(value) != _CONTENT:
        raise ValueError("Invalid Pondle fields")
    if value["producer"] != "Potbot" or value["kind"] != "reasoning.result":
        raise ValueError("Invalid Pondle type or producer")
    if not isinstance(value["result_id"], str) or not _HEX.fullmatch(value["result_id"]):
        raise ValueError("Invalid Pondle result identity")
    if value["source"] not in ("hosted", "interactive", "native_checked"):
        raise ValueError("Invalid Pondle source")
    for key, limit in (("model", 512), ("provider", 128), ("role", 64)):
        label = value[key]
        if not isinstance(label, str) or not label or len(label) > limit or any(ord(c) < 32 for c in label):
            raise ValueError("Invalid Pondle label")
    if value["role"] not in REASONING_ROLES:
        raise ValueError("Pondles require a reasoning role")
    if type(value["completed_ns"]) is not int or not 0 < value["completed_ns"] < 2**63:
        raise ValueError("Invalid Pondle completion time")
    if type(value["truncated"]) is not bool:
        raise ValueError("Invalid Pondle truncation flag")
    text = value["text"]
    if text is None:
        if value["truncated"]:
            raise ValueError("An omitted result cannot be truncated")
    elif not isinstance(text, str) or len(text) > MAX_TEXT_BYTES:
        raise ValueError("Invalid Pondle text")
    usage = value["usage"]
    if usage is not None and (not isinstance(usage, dict) or not usage or set(usage) - _USAGE
            or any(type(n) is not int or not 0 <= n < 2**53 for n in usage.values())):
        raise ValueError("Invalid Pondle usage")
    try:
        if text is not None and len(text.encode("utf-8")) > MAX_TEXT_BYTES:
            raise ValueError("Pondle result exceeds UTF-8 byte budget")
        encoded = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
        if len(encoded) > MAX_EVENT_BYTES:
            raise ValueError("Pondle exceeds event budget")
        return json.loads(encoded)
    except (UnicodeError, TypeError, OverflowError, RecursionError) as exc:
        raise ValueError("Invalid Pondle JSON") from exc


def validated_pondle(record, event):
    if not isinstance(event, dict) or set(event) != _CONTENT | _ENVELOPE:
        raise ValueError("Invalid Pondle envelope")
    if (record.get("producer") != "Potbot" or event["producer"] != record["producer"]
            or event["pid"] != record["pid"] or event["instance_id"] != record["instance_id"]
            or not isinstance(event["instance_id"], str) or not _HEX.fullmatch(event["instance_id"])
            or type(event["schema"]) is not int or event["schema"] != moves.SCHEMA
            or not all(type(event[k]) is int and 0 < event[k] < 2**63
                       for k in ("pid", "sequence", "timestamp_ns"))):
        raise ValueError("Mismatched Pondle identity or schema")
    return {**checked_content({k: event[k] for k in _CONTENT}),
            **{k: event[k] for k in _ENVELOPE}}


_queue = queue.Queue(maxsize=MAX_QUEUE)
_guard = threading.Lock()
_worker = None


def _dispatch():
    first = None
    while True:
        content = _queue.get()
        try:
            service = moves.ensure_service(producer="Potbot")
            if service is not None:
                if first != service.instance_id:
                    service.pondle_interested.wait(8)
                    first = service.instance_id
                service.publish_pondle(content)
        except Exception as exc:
            log.warning("Pondle delivery unavailable (%s)", type(exc).__name__)
        finally:
            _queue.task_done()


def publish_pondle(*, result_id, model, provider, role, completed_ns, text,
                   usage=None, truncated=False, source="hosted"):
    """Queue a completed result without waiting for the desktop or network.

    False means disabled/full; true means queued, not delivered. No replay.
    The sender owns the text-disclosure policy and must pass only public-to-the-
    local-monitor response data, not hidden deliberation or prompts.
    """
    global _worker
    if os.environ.get("VIBEFLOW_PONDLES") == "0" or os.environ.get("VIBEFLOW_MOVES") == "0":
        return False
    content = checked_content(dict(producer="Potbot", kind="reasoning.result", result_id=result_id,
                                   model=model, provider=provider, role=role, completed_ns=completed_ns,
                                   text=text, usage=usage, truncated=truncated, source=source))
    with _guard:
        try:
            _queue.put_nowait(content)
        except queue.Full:
            return False
        if _worker is None or not _worker.is_alive():
            _worker = threading.Thread(target=_dispatch, name="vibeflow-pondles", daemon=True)
            _worker.start()
    return True


def flush_pondles(timeout=3):
    end = time.monotonic() + max(0, timeout)
    while _queue.unfinished_tasks and time.monotonic() < end:
        time.sleep(.02)
    return not _queue.unfinished_tasks


atexit.register(flush_pondles)


def _after_fork():
    global _queue, _guard, _worker
    _queue = queue.Queue(maxsize=MAX_QUEUE)
    _guard = threading.Lock()
    _worker = None


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_after_fork)
