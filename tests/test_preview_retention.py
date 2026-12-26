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


@pytest.mark.parametrize("value", ["-1", "oops", "1.5", "", "１２"])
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
