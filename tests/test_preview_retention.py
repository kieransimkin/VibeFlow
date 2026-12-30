"""Synthetic safety, bounded growth, restart and automatic receipt regressions."""
from pathlib import Path

import pytest

from danceflow_vibeflow import moves_receiver as r
from danceflow_vibeflow.preview_retention import preview_budget
from test_moves_tray import event, wait_for


def preview(history, index, **extra):
    record = {"pid": 42, "instance_id": "a" * 32, "producer": "FrameRudiments"}
    labels = {"operation": "render", "phase": "render-frame", "frame_index": index, **extra}
    return history.put(*event(index + 1, record=record, stage="final", **labels))


def indices(history):
    return sorted(f.metadata["frame_index"] for f in history.recent(limit=500))


def test_automatic_receipt_thins_frames_and_keeps_latest(tmp_path):
    history = r.History(tmp_path)
    for index in range(128):
        latest = preview(history, index)
    assert indices(history) == [0, 60, 120, 127]
    assert latest.path.is_file()
    assert len(list(history.images.rglob("*.png"))) == 4
    # Repeated maintenance has no further side effects.
    assert history.prune_render_previews().removed == 0
    assert r.History(tmp_path).stats() == history.stats()


@pytest.mark.parametrize("operation", ["bitmap", "cli", "julia-animation"])
def test_legacy_and_custom_job_labels_still_bound_video_frames(tmp_path, operation):
    history = r.History(tmp_path)
    for index in range(8):
        preview(history, index, operation=operation)
    assert indices(history) == [0, 7]


def test_preview_budget_across_jobs_keeps_newest_even_if_oversized(tmp_path):
    history = r.History(tmp_path)
    frames = [preview(history, index, job_id=str(index)) for index in range(7)]
    history.preview_bytes = frames[0].size_bytes * 2
    result = history.prune_render_previews()
    assert result.removed == 5
    assert indices(history) == [5, 6]
    assert result.retained_bytes <= history.preview_bytes
    history.preview_bytes = 1
    assert history.prune_render_previews().retained == 1
    assert indices(history) == [6]


def test_artwork_tiles_workflows_and_asset_files_are_never_evicted(tmp_path):
    history = r.History(tmp_path)
    protected = [history.put(*event(1, stage="final")),
                 history.put(*event(2, stage="tile", frame_index=2)),
                 preview(history, 2, workflow_role="output", workflow={"schema": 1,
                     "id": "run", "node": "image", "label": "Test", "title": "Artwork",
                     "kind": "zoom", "parents": []}),
                 preview(history, 3, phase="not-render-frame")]
    asset = history.assets.files / "keep.mp4"
    asset.write_bytes(b"video stays")
    for index in range(10, 19):
        preview(history, index)
    history.preview_bytes = 1
    history.prune_render_previews()
    assert all(history.get(f.id) == f and f.path.is_file() for f in protected)
    assert asset.read_bytes() == b"video stays"


def test_opt_out_preserves_every_frame_including_restart(tmp_path, monkeypatch):
    monkeypatch.setenv("VIBEFLOW_RENDER_PREVIEW_MIB", "0")
    history = r.History(tmp_path)
    for index in range(20):
        preview(history, index)
    assert history.prune_render_previews().removed == 0
    assert r.History(tmp_path).prune_render_previews().removed == 0
    assert history.stats()[0] == 20


@pytest.mark.parametrize("value", ["-1", "oops", "1.5", "", "Ã¯Â¼â€˜Ã¯Â¼â€™"])
def test_bad_config_cannot_expand_cleanup(value, monkeypatch):
    monkeypatch.setenv("VIBEFLOW_RENDER_PREVIEW_MIB", value)
    with pytest.raises(ValueError, match="nonnegative integer"):
        preview_budget()


def test_locked_file_keeps_row_and_is_retried(tmp_path, monkeypatch):
    history = r.History(tmp_path)
    frames = [preview(history, index) for index in range(3)]
    original = Path.unlink

    def locked(path, *args, **kwargs):
        if path == frames[1].path:
            raise PermissionError("busy")
        return original(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "unlink", locked)
        result = history.prune_render_previews()
    assert result.failed == 1 and history.get(frames[1].id) == frames[1]
    assert frames[1].path.is_file()
    assert history.prune_render_previews().removed == 1
    assert history.get(frames[1].id) is None


def test_missing_file_from_interrupted_prune_is_reconciled(tmp_path):
    history = r.History(tmp_path)
    frame = preview(history, 0)
    frame.path.unlink()
    history.prune_render_previews()
    assert history.get(frame.id) is None
    assert history.stats() == (0, 0)


def test_untrusted_index_path_and_changed_file_are_preserved(tmp_path):
    history = r.History(tmp_path / "archive")
    frames = [preview(history, index) for index in range(4)]
    outside = tmp_path / "outside.png"
    outside.write_bytes(b"keep original")
    with history._connection() as db:
        db.execute("UPDATE frames SET relative_path=? WHERE id=?", (str(outside), frames[1].id))
    frames[2].path.write_bytes(b"changed")
    result = history.prune_render_previews()
    assert result.failed == 2
    assert outside.read_bytes() == b"keep original"
    assert frames[2].path.read_bytes() == b"changed"
    assert history.get(frames[1].id) is not None
    assert history.get(frames[2].id) is not None


def test_receiver_startup_cleans_existing_history_without_new_events(tmp_path, monkeypatch):
    monkeypatch.setenv("VIBEFLOW_RENDER_PREVIEW_MIB", "0")
    old = r.History(tmp_path)
    for index in range(20):
        preview(old, index)
    monkeypatch.delenv("VIBEFLOW_RENDER_PREVIEW_MIB")
    fresh = r.History(tmp_path)
    monkeypatch.setattr(r, "discover", lambda _: [])
    receiver = r.Receiver(fresh, interval=.02).start()
    try:
        wait_for(lambda: fresh.stats()[0] == 2)
        assert indices(fresh) == [0, 19]
    finally:
        assert receiver.close()


def test_housekeeping_failure_does_not_negatively_ack_saved_frame(tmp_path, monkeypatch):
    history = r.History(tmp_path)

    def denied():
        raise PermissionError("busy")

    monkeypatch.setattr(history, "prune_render_previews", denied)
    for index in range(8):
        latest = preview(history, index)
    assert latest.path.is_file() and history.get(latest.id) == latest
    assert "PermissionError" in history.retention_error


def raster(history, sequence, stage="tile", producer="RasterMoves", **labels):
    record = {"pid": 42, "instance_id": "c" * 32, "producer": producer}
    return history.put(*event(sequence, record=record, stage=stage, **labels))


def grouped(**extra):
    return {"schema": 1, "id": "run", "node": "node", "parents": [],
            "label": "Node", "title": "Zoom", "kind": "zoom",
            "zoom": 2, "world_xywh": [0.0, 0.0, 1.0, 1.0], **extra}


def test_raster_default_decimal_budget_and_explicit_opt_out(tmp_path, monkeypatch):
    from danceflow_vibeflow.preview_retention import raster_preview_budget
    monkeypatch.delenv("VIBEFLOW_RASTER_PREVIEW_BYTES", raising=False)
    assert raster_preview_budget() == 1_000_000_000
    monkeypatch.setenv("VIBEFLOW_RASTER_PREVIEW_BYTES", "0")
    history = r.History(tmp_path)
    frames = [raster(history, n) for n in range(1, 10)]
    assert history.prune_raster_previews().removed == 0
    assert all(frame.path.is_file() for frame in frames)
    monkeypatch.setenv("VIBEFLOW_RASTER_PREVIEW_BYTES", "1")
    fresh = r.History(tmp_path)
    first = raster(fresh, 10)
    assert fresh.stats() == (1, first.size_bytes)
    assert first.path.is_file()


@pytest.mark.parametrize("value", ["-1", "", "1.5", "NaN", "12 MiB"])
def test_invalid_raster_budget_is_not_silently_aggressive(monkeypatch, value):
    from danceflow_vibeflow.preview_retention import raster_preview_budget
    monkeypatch.setenv("VIBEFLOW_RASTER_PREVIEW_BYTES", value)
    with pytest.raises(ValueError, match="nonnegative integer"):
        raster_preview_budget()


def test_raster_classification_preserves_every_protected_kind(tmp_path, monkeypatch):
    monkeypatch.setenv("VIBEFLOW_RASTER_PREVIEW_BYTES", "0")
    history = r.History(tmp_path)
    discard = [raster(history, 1), raster(history, 2, stage="stitched"),
               raster(history, 3, workflow=grouped()),
               raster(history, 4, stage="stitched", workflow=grouped()),
               raster(history, 5, workflow=grouped(), workflow_role="intermediate")]
    protected = [
        raster(history, 6, stage="final"),
        raster(history, 7, stage="final", workflow=grouped()),
        raster(history, 8, stage="output"),
        raster(history, 9, stage="asset"),
        raster(history, 10, stage="cached"),
        raster(history, 11, stage="unknown"),
        raster(history, 12, producer="FrameRudiments"),
        raster(history, 13, producer="PixelCue", stage="stitched"),
        raster(history, 14, workflow=grouped(), workflow_role="output"),
        raster(history, 15, workflow=grouped(), workflow_role="cached"),
        raster(history, 16, workflow=grouped(), workflow_role="fragment"),
        raster(history, 17, workflow=grouped(), workflow_role="future-role"),
        raster(history, 18, workflow=grouped(role="output")),
        raster(history, 19, workflow_role="output"),
        raster(history, 20, workflow={"schema": 77}),
        raster(history, 21, role="asset"),
    ]
    saved = {f.id: f.path.read_bytes() for f in protected}
    kept = raster(history, 22, stage="stitched")
    v = preview(history, 0)
    asset = history.assets.files / "original.png"
    asset.write_bytes(b"persistent asset bytes")
    history.raster_preview_bytes = 1
    result = history.prune_raster_previews()
    assert result.removed == len(discard)
    assert result.retained == 1 and result.retained_bytes == kept.size_bytes
    assert all(history.get(f.id) is None and not f.path.exists() for f in discard)
    assert kept.path.is_file() and history.get(v.id) == v
    assert all(history.get(f.id) == f and f.path.read_bytes() == saved[f.id] for f in protected)
    assert asset.read_bytes() == b"persistent asset bytes"


def test_raster_periodic_receipt_caps_only_older_images(tmp_path):
    history = r.History(tmp_path)
    first = raster(history, 1)
    history.raster_preview_bytes = first.size_bytes * 2
    for n in range(2, 10):
        newest = raster(history, n, stage="stitched" if n == 9 else "tile")
    assert history.stats() == (2, newest.size_bytes * 2)
    assert newest.path.is_file() and not first.path.exists()
    assert history.prune_raster_previews().removed == 0


def test_receiver_startup_prunes_existing_raster_without_new_receipt(tmp_path, monkeypatch):
    monkeypatch.setenv("VIBEFLOW_RASTER_PREVIEW_BYTES", "0")
    old = r.History(tmp_path)
    for n in range(1, 10):
        newest = raster(old, n, workflow=grouped())
    final = raster(old, 10, stage="final")
    monkeypatch.setenv("VIBEFLOW_RASTER_PREVIEW_BYTES", "1")
    fresh = r.History(tmp_path)
    monkeypatch.setattr(r, "discover", lambda _: [])
    receiver = r.Receiver(fresh, interval=.02).start()
    try:
        wait_for(lambda: fresh.stats()[0] == 2)
        assert fresh.get(newest.id) == newest and fresh.get(final.id) == final
        assert newest.path.is_file() and final.path.is_file()
    finally:
        assert receiver.close()


def test_raster_lock_changed_path_missing_and_alias(tmp_path, monkeypatch):
    monkeypatch.setenv("VIBEFLOW_RASTER_PREVIEW_BYTES", "0")
    history = r.History(tmp_path / "archive")
    locked, changed, badpath, missing, alias, newest = [raster(history, n) for n in range(1, 7)]
    final = raster(history, 7, stage="final")
    outside = tmp_path / "outside.png"
    outside.write_bytes(b"protected external image")
    changed.path.write_bytes(b"changed")
    missing.path.unlink()
    with history._connection() as db:
        db.execute("UPDATE frames SET relative_path=? WHERE id=?", (str(outside), badpath.id))
        db.execute("UPDATE frames SET relative_path=? WHERE id=?", (alias.path.relative_to(history.root).as_posix(), final.id))
    history.raster_preview_bytes = 1
    original_unlink = Path.unlink
    def deny(path, *args, **kwargs):
        if path == locked.path:
            raise PermissionError("busy")
        return original_unlink(path, *args, **kwargs)
    with monkeypatch.context() as patch:
        patch.setattr(Path, "unlink", deny)
        result = history.prune_raster_previews()
    assert result.failed == 4 and result.removed == 0
    assert history.get(missing.id) is None
    assert all(history.get(f.id) is not None for f in (locked, changed, badpath, alias, newest, final))
    assert all(f.path.is_file() for f in (locked, changed, badpath, alias, newest, final))
    assert outside.read_bytes() == b"protected external image"
    assert history.prune_raster_previews().removed == 1
    assert not locked.path.exists()


def test_raster_symlink_is_not_followed(tmp_path, monkeypatch):
    monkeypatch.setenv("VIBEFLOW_RASTER_PREVIEW_BYTES", "0")
    history = r.History(tmp_path / "archive")
    first, newest = raster(history, 1), raster(history, 2)
    outside = tmp_path / "outside.png"
    outside.write_bytes(first.path.read_bytes())
    first.path.unlink()
    try:
        first.path.symlink_to(outside)
    except OSError:
        pytest.skip("Creating a symlink is not permitted on this host")
    history.raster_preview_bytes = 1
    assert history.prune_raster_previews().failed == 1
    assert history.get(first.id) is not None and first.path.is_symlink()
    assert outside.is_file() and newest.path.is_file()


def test_raster_cleanup_failure_does_not_fail_receipt(tmp_path, monkeypatch):
    history = r.History(tmp_path)
    def denied():
        raise PermissionError("busy")
    monkeypatch.setattr(history, "prune_raster_previews", denied)
    frame = raster(history, 1)
    assert frame.path.is_file() and history.get(frame.id) == frame
    assert "PermissionError" in history.retention_error
    history.prune_render_previews()
    assert "PermissionError" in history.retention_error


def test_raster_prune_serializes_with_other_history_writer(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    monkeypatch.setenv("VIBEFLOW_RASTER_PREVIEW_BYTES", "0")
    history = r.History(tmp_path)
    first, newest = raster(history, 1), raster(history, 2)
    writer = r.History(tmp_path)
    history.raster_preview_bytes = 1
    entering, release, attempted = Event(), Event(), Event()
    unlink = Path.unlink
    def pause(path, *args, **kwargs):
        if path == first.path:
            entering.set()
            assert release.wait(3)
        return unlink(path, *args, **kwargs)
    def write_again():
        attempted.set()
        return raster(writer, 1)
    with monkeypatch.context() as patch:
        patch.setattr(Path, "unlink", pause)
        with ThreadPoolExecutor(max_workers=2) as executor:
            cleanup = executor.submit(history.prune_raster_previews)
            assert entering.wait(3)
            put = executor.submit(write_again)
            try:
                assert attempted.wait(1)
                # The independent connection cannot read/replace the soon-to-be-pruned row.
                assert not put.done()
            finally:
                release.set()
            assert cleanup.result(timeout=3).removed == 1
            saved = put.result(timeout=3)
    assert saved.id != first.id and history.get(saved.id) == saved
    assert saved.path.is_file() and newest.path.is_file()


def test_raster_eviction_preserves_registered_workflow_output_and_ancestry(tmp_path, monkeypatch):
    from danceflow_vibeflow.moves_composite import Tree, compose
    monkeypatch.setenv("VIBEFLOW_RASTER_PREVIEW_BYTES", "0")
    history = r.History(tmp_path)
    partial = raster(history, 1, workflow=grouped(node="parent"))
    parent = raster(history, 2, stage="final", workflow=grouped(node="parent"), workflow_role="output")
    child_partial = raster(history, 3, workflow=grouped(node="child", parents=["parent"]))
    child = raster(history, 4, stage="final", workflow=grouped(node="child", parents=["parent"]),
                   workflow_role="output")
    newest = raster(history, 5, stage="stitched", workflow=grouped(node="child", parents=["parent"]))
    history.raster_preview_bytes = 1
    assert history.prune_raster_previews().removed == 2
    assert not partial.path.exists() and not child_partial.path.exists()
    tree = Tree.read(history, "run/run")
    assert tree.nodes["child"].parents == ("parent",)
    assert tree.nodes["parent"].preferred().complete == parent
    assert tree.nodes["child"].preferred().complete == child
    assert compose(tree.nodes["child"].preferred()).size == (4, 3)
    assert newest.path.is_file() and parent.path.is_file() and child.path.is_file()
