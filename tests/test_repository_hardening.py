"""Portable regression tests for the Potbot repository/scratch contract."""
import errno
import os
from pathlib import Path
import stat
import subprocess
import sys

import pytest

from danceflow_vibeflow import temporary as t


def test_child_environment_and_cleanup(tmp_path):
    owner = t.TemporaryDirectory(dir=tmp_path)
    with owner as scratch:
        subprocess.run([sys.executable, "-c", "import pathlib,tempfile; p=pathlib.Path(tempfile.gettempdir())/'é.txt'; p.write_bytes(b'abc'); assert p.read_bytes()==b'abc'"], env=owner.environment(), check=True)
        assert (Path(scratch) / "é.txt").read_bytes() == b"abc"
    assert not Path(scratch).exists()


def test_exclusive_file_retries_collision_not_denial(tmp_path, monkeypatch):
    (tmp_path / "test-duplicate.tmp").write_text("keep")
    names = iter(["duplicate", "unique"])
    monkeypatch.setattr(t, "_unique_name", lambda: next(names))
    fd, path = t.allocate_file(tmp_path, prefix="test-", suffix=".tmp")
    os.close(fd)
    assert path.name == "test-unique.tmp"
    assert (tmp_path / "test-duplicate.tmp").read_text() == "keep"
    calls = []
    def denied(*args):
        calls.append(args)
        raise PermissionError(errno.EACCES, "denied")
    monkeypatch.setattr(t, "_unique_name", lambda: "denied")
    with monkeypatch.context() as patch:
        patch.setattr(t.os, "open", denied)
        with pytest.raises(PermissionError):
            t.allocate_file(tmp_path)
    assert len(calls) == 1


def test_unique_checkout_root_and_atomic_io(tmp_path, tmp_path_factory):
    first = tmp_path_factory.mktemp("same")
    second = tmp_path_factory.mktemp("same")
    assert first != second
    assert first.parent == second.parent == tmp_path_factory.getbasetemp()
    p = tmp_path / "a"
    p.write_bytes(b"payload")
    q = p.with_name("b")
    p.replace(q)
    assert q.read_bytes() == b"payload"
    q.unlink()
    if os.name == "nt" and not os.environ.get("GITHUB_ACTIONS") and not os.environ.get("VIBEFLOW_CUSTOM_TEST_ROOT"):
        # Default runner uses LocalAppData; explicitly selected roots may differ.
        assert tmp_path.is_absolute()


@pytest.mark.skipif(not t._POSIX_FD_CLEANUP, reason="descriptor-relative POSIX cleanup")
def test_readonly_tree_preserves_external_links(tmp_path):
    outside = tmp_path / "outside"
    outside.write_bytes(b"keep")
    outside.chmod(0o400)
    outside_dir = tmp_path / "external-dir"
    outside_dir.mkdir()
    owner = t.TemporaryDirectory(dir=tmp_path)
    nested = Path(owner.name) / "immutable"
    nested.mkdir()
    os.link(outside, nested / "hardlink")
    (nested / "symlink").symlink_to(outside_dir, target_is_directory=True)
    nested.chmod(0o555)
    owner.cleanup()
    assert outside.read_bytes() == b"keep"
    assert stat.S_IMODE(outside.stat().st_mode) == 0o400
    assert outside_dir.is_dir() and not Path(owner.name).exists()


@pytest.mark.skipif(os.name != "posix", reason="root substitution fixture uses POSIX permissions")
def test_replaced_scratch_refuses_cleanup(tmp_path):
    owner = t.TemporaryDirectory(dir=tmp_path)
    original = Path(owner.name)
    moved = original.with_name("original")
    original.rename(moved)
    original.mkdir()
    (original / "keep").write_text("other owner's data")
    with pytest.raises(t.TemporaryStorageError):
        owner.cleanup()
    assert (original / "keep").is_file()
    (original / "keep").unlink()
    original.rmdir()
    moved.rename(original)
    owner.cleanup()


def test_windows_sharing_retry(monkeypatch, tmp_path):
    owner = t.TemporaryDirectory(dir=tmp_path)
    remove = t._remove_tree
    calls = []
    def transient(path, **kwargs):
        calls.append(path)
        if len(calls) < 3:
            failure = OSError("locked")
            failure.winerror = 32
            raise failure
        remove(path, **kwargs)
    with monkeypatch.context() as patch:
        patch.setattr(t, "_WINDOWS", True)
        patch.setattr(t, "_remove_tree", transient)
        patch.setattr(t.time, "sleep", lambda _: None)
        owner.cleanup()
    assert len(calls) == 3 and not owner.path.exists()


def test_failed_cleanup_preserves_primary_exception(monkeypatch, tmp_path):
    owner = t.TemporaryDirectory(dir=tmp_path)
    def denied(*a, **k):
        raise PermissionError("locked")
    with monkeypatch.context() as patch:
        patch.setattr(t, "_remove_tree", denied)
        with pytest.warns(RuntimeWarning, match="retained"):
            with pytest.raises(ValueError, match="primary"):
                with owner:
                    raise ValueError("primary")
    assert owner.path.is_dir()
    owner.cleanup()


def test_preflight_refuses_denied_allocation(tmp_path, monkeypatch):
    real_mkdir = Path.mkdir
    def denied(self, *args, **kwargs):
        if self.name.startswith("blocked-"):
            raise PermissionError(errno.EACCES, "denied")
        return real_mkdir(self, *args, **kwargs)
    with monkeypatch.context() as patch:
        patch.setattr(Path, "mkdir", denied)
        with pytest.raises(t.TemporaryStorageError, match="allocation failed"):
            t.TemporaryDirectory(prefix="blocked-", dir=tmp_path)
