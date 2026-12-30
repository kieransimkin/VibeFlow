"""Bounded independent caches for disposable video and raster intermediate previews."""
from __future__ import annotations

from dataclasses import dataclass
import json
import os
import re
import stat

from .temporary import ordinary_directory
from .moves_workflow import checked_workflow

DEFAULT_PREVIEW_BYTES = 512 * 1024**2
DEFAULT_RASTER_PREVIEW_BYTES = 1_000_000_000
PREVIEW_STRIDE = 60
_INSTANCE = re.compile(r"[0-9a-f]{32}\Z")


def preview_budget() -> int:
    """Zero explicitly opts out. Reject bad configuration instead of deleting more."""
    value = os.environ.get("VIBEFLOW_RENDER_PREVIEW_MIB", str(DEFAULT_PREVIEW_BYTES // 1024**2))
    if not value.isascii() or not value.isdecimal():
        raise ValueError("VIBEFLOW_RENDER_PREVIEW_MIB must be a nonnegative integer")
    return int(value) * 1024**2


def is_render_preview(m: dict) -> bool:
    """Require the precise full-frame video event, not a final generated image."""
    return (m.get("producer") == "FrameRudiments"
            and m.get("phase") == "render-frame" and m.get("stage") == "final"
            and type(m.get("frame_index")) is int and m["frame_index"] >= 0
            and not m.get("workflow") and not m.get("workflow_role")
            and m.get("canvas") == [m.get("width"), m.get("height")]
            and m.get("rect") == [0, 0, m.get("width"), m.get("height")])


def raster_preview_budget() -> int:
    """Decimal bytes; zero explicitly opts out of raster intermediate retention."""
    value = os.environ.get("VIBEFLOW_RASTER_PREVIEW_BYTES", str(DEFAULT_RASTER_PREVIEW_BYTES))
    if not value.isascii() or not value.isdecimal():
        raise ValueError("VIBEFLOW_RASTER_PREVIEW_BYTES must be a nonnegative integer")
    return int(value)


def is_raster_preview(m: dict) -> bool:
    """Only explicit RasterMoves intermediate bitmaps, including grouped previews."""
    if (m.get("producer") != "RasterMoves" or m.get("stage") not in ("tile", "stitched")
            or m.get("retention_protected") or "role" in m):
        return False
    if "workflow" not in m:
        return "workflow_role" not in m
    workflow = m["workflow"]
    return (isinstance(workflow, dict) and checked_workflow(workflow) == workflow
            and ("workflow_role" not in m or m["workflow_role"] == "intermediate"))


@dataclass(frozen=True)
class PruneResult:
    removed: int = 0
    bytes_removed: int = 0
    retained: int = 0
    retained_bytes: int = 0
    failed: int = 0


def prune(history) -> PruneResult:
    """Called under History's lock; SQLite serializes other archive writers.

    Keep first/latest and every 60th frame in each job, then evict oldest
    remaining previews to meet the shared budget. Keep the newest preview even
    if that single PNG exceeds the budget. Actual artwork, tiles, workflow
    images and generated file attachments are outside this cache.
    """
    budget = history.preview_bytes
    if not budget:
        return PruneResult()
    if not ordinary_directory(history.root) or not ordinary_directory(history.images):
        raise OSError("Preview cleanup refuses a redirected archive")
    with history._connection() as db:
        db.execute("BEGIN IMMEDIATE")
        rows = db.execute("SELECT id,metadata,relative_path,size_bytes FROM frames "
                          "WHERE json_extract(metadata,'$.producer')='FrameRudiments' "
                          "AND json_extract(metadata,'$.phase')='render-frame' ORDER BY id").fetchall()
        candidates, failed = [], 0
        for ident, raw, relative, size in rows:
            m = json.loads(raw)
            if not is_render_preview(m):
                continue
            instance, sequence = m.get("instance_id"), m.get("sequence")
            if (not isinstance(instance, str) or not _INSTANCE.fullmatch(instance)
                    or type(sequence) is not int or sequence <= 0
                    or relative != f"images/{instance}/{sequence:020d}.png"):
                failed += 1
                continue
            path = history.root / relative
            if not ordinary_directory(path.parent):
                raise OSError("Preview cleanup refuses a redirected instance")
            try:
                info = path.lstat()
            except FileNotFoundError:
                # Recover an interrupted prior prune, without following any path.
                db.execute("DELETE FROM frames WHERE id=?", (ident,))
                continue
            if (not stat.S_ISREG(info.st_mode) or path.is_symlink()
                    or getattr(info, "st_file_attributes", 0)
                    & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
                    or info.st_size != size):
                failed += 1
                continue
            candidates.append((ident, m, path, size))
        if not candidates:
            return PruneResult(failed=failed)
        endpoints = {}
        for ident, m, _, _ in candidates:
            key = (m["instance_id"], m["job_id"])
            first, _last = endpoints.get(key, (ident, ident))
            endpoints[key] = first, ident
        keep = {ident for ident, m, _, _ in candidates
                if m["frame_index"] % PREVIEW_STRIDE == 0
                or ident in endpoints[(m["instance_id"], m["job_id"])]}
        remaining = sum(size for ident, _, _, size in candidates if ident in keep)
        newest = candidates[-1][0]
        for ident, _, _, size in candidates:
            if remaining <= budget:
                break
            if ident in keep and ident != newest:
                keep.remove(ident)
                remaining -= size
        removed, released = 0, 0
        for ident, _, path, size in candidates:
            if ident in keep:
                continue
            try:
                path.unlink()
            except OSError:
                # A locked file keeps its index and will be retried next pass.
                failed += 1
                remaining += size
                keep.add(ident)
                continue
            db.execute("DELETE FROM frames WHERE id=?", (ident,))
            removed += 1
            released += size
        return PruneResult(removed, released, len(keep), remaining, failed)


def _ordinary_raster_file(path, size):
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or path.is_symlink()
            or getattr(info, "st_file_attributes", 0)
            & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
            or info.st_nlink != 1 or info.st_size != size):
        raise OSError("Raster preview is not an unchanged ordinary archive file")
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def prune_raster(history) -> PruneResult:
    """Oldest-first under the same archive writer transaction as receipt.

    Do not inspect or follow producer source paths. Keep protected workflow roles
    and all final-stage bitmaps; only disposable tile/stitched PNG rows expire.
    """
    budget = history.raster_preview_bytes
    if not budget:
        return PruneResult()
    if not ordinary_directory(history.root) or not ordinary_directory(history.images):
        raise OSError("Raster preview cleanup refuses a redirected archive")
    with history._connection() as db:
        db.execute("BEGIN IMMEDIATE")
        rows = db.execute(
            "SELECT id,instance_id,sequence,stage,metadata,relative_path,size_bytes FROM frames "
            "WHERE json_extract(metadata,'$.producer')='RasterMoves' "
            "AND stage IN ('tile','stitched') ORDER BY id").fetchall()
        candidates = []
        failed = retained = remaining = 0
        for ident, instance, sequence, stage, raw, relative, size in rows:
            m = json.loads(raw)
            if not is_raster_preview(m):
                continue
            if type(size) is not int or size <= 0:
                failed += 1
                continue
            if (not isinstance(instance, str) or not _INSTANCE.fullmatch(instance)
                    or type(sequence) is not int or sequence <= 0
                    or (instance, sequence, stage) != (m.get("instance_id"), m.get("sequence"), m.get("stage"))
                    or relative != f"images/{instance}/{sequence:020d}.png"
                    or db.execute("SELECT 1 FROM frames WHERE relative_path=? AND id<>? LIMIT 1",
                                  (relative, ident)).fetchone() is not None):
                failed += 1
                continue
            path = history.root / relative
            try:
                if not ordinary_directory(path.parent):
                    raise OSError("Raster preview cleanup refuses a redirected instance")
            except OSError:
                failed += 1
                continue
            try:
                identity = _ordinary_raster_file(path, size)
            except FileNotFoundError:
                # Interrupted unlink/commit; never reconcile any protected row.
                db.execute("DELETE FROM frames WHERE id=?", (ident,))
                continue
            except OSError:
                failed += 1
                retained += 1
                remaining += size
                continue
            candidates.append((ident, path, size, identity))
            remaining += size
            retained += 1
        if not candidates:
            return PruneResult(retained=retained, retained_bytes=remaining, failed=failed)
        newest = candidates[-1][0]
        removed = released = 0
        for ident, path, size, identity in candidates:
            if remaining <= budget or ident == newest:
                break
            try:
                if (not ordinary_directory(history.root) or not ordinary_directory(history.images)
                        or not ordinary_directory(path.parent)
                        or _ordinary_raster_file(path, size) != identity):
                    raise OSError("Raster preview path changed during cleanup")
                path.unlink()
            except OSError:
                failed += 1
                continue
            db.execute("DELETE FROM frames WHERE id=?", (ident,))
            remaining -= size
            retained -= 1
            removed += 1
            released += size
        return PruneResult(removed, released, retained, remaining, failed)
