"""Owned scratch storage; adapted from Synsphere/Potbot's temporary.py.

Source: 060dddf16ee5ed57c188d09cb080147891848b59 (blob 8b20809d).
Private IPC/archive directories have their own ownership policy. Never widen
an existing parent's ACL. Only disposable owned directories may have missing
owner permission bits restored during descriptor-relative POSIX cleanup.
"""
from __future__ import annotations

import os
import re
import shutil
import stat
import sys
import time
import warnings
from base64 import urlsafe_b64encode
from collections.abc import Mapping
from pathlib import Path
from uuid import uuid4

_WINDOWS = os.name == "nt"
_POSIX_FD_CLEANUP = (
    os.name == "posix"
    and hasattr(os, "O_DIRECTORY") and hasattr(os, "O_NOFOLLOW")
    and hasattr(os, "fchmod")
    and {os.open, os.stat, os.unlink, os.rmdir} <= os.supports_dir_fd
    and os.scandir in os.supports_fd
)
_COMPONENT = re.compile(r"[A-Za-z0-9._-]{0,64}\Z")


class TemporaryStorageError(OSError):
    """An inaccessible or unsuccessfully cleaned scratch allocation."""


def _unique_name() -> str:
    return urlsafe_b64encode(uuid4().bytes).decode("ascii").rstrip("=")


def ordinary_directory(path: Path) -> bool:
    info = path.lstat()
    return (stat.S_ISDIR(info.st_mode) and not path.is_symlink()
            and not getattr(info, "st_file_attributes", 0)
            & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0))


def create_directory(path: Path) -> Path:
    """Retain inherited Windows ACLs, rather than mkdir(0700)'s protected DACL."""
    path = Path(path)
    path.mkdir(mode=0o777 if _WINDOWS else 0o700, parents=True, exist_ok=True)
    if not ordinary_directory(path):
        raise TemporaryStorageError(f"Scratch root is not an ordinary directory: {path}")
    return path


def scratch_root(root: Path | None = None) -> Path:
    if root is None:
        configured = os.environ.get("VIBEFLOW_TEMP_ROOT")
        root = Path(configured) if configured else Path.cwd() / ".vibeflow" / "temporary"
    return create_directory(Path(root).absolute())


def allocate_file(parent: Path, *, prefix: str = "vf-", suffix: str = "") -> tuple[int, Path]:
    """Reserve an atomic destination-local file; retry actual collisions only."""
    if not _COMPONENT.fullmatch(prefix) or not _COMPONENT.fullmatch(suffix):
        raise ValueError("Temporary names must be bounded path components")
    flags = os.O_RDWR | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    for _ in range(8):
        path = Path(parent) / (prefix + _unique_name() + suffix)
        try:
            return os.open(path, flags, 0o600), path
        except FileExistsError:
            continue
    raise FileExistsError(f"Temporary file name collisions at {parent}")


def _directory_identity(info: os.stat_result) -> tuple[int, int]:
    if not stat.S_ISDIR(info.st_mode):
        raise TemporaryStorageError("Scratch directory was replaced by a non-directory")
    return info.st_dev, info.st_ino


def _same_directory(info: os.stat_result, identity: tuple[int, int]) -> None:
    if _directory_identity(info) != identity:
        raise TemporaryStorageError("Scratch directory identity changed during cleanup")


def _remove_posix_tree(path: Path, expected_identity: tuple[int, int]) -> None:
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)

    def empty(directory: int, device: int) -> None:
        info = os.fstat(directory)
        if info.st_dev != device:
            raise TemporaryStorageError("Refusing a cross-device scratch subtree")
        mode = stat.S_IMODE(info.st_mode)
        if mode & stat.S_IRWXU != stat.S_IRWXU:
            if info.st_uid != os.geteuid():
                raise PermissionError("Refusing to repair a foreign-owned scratch directory")
            os.fchmod(directory, mode | stat.S_IRWXU)
        with os.scandir(directory) as entries:
            for entry in entries:
                try:
                    child_info = entry.stat(follow_symlinks=False)
                    if not stat.S_ISDIR(child_info.st_mode):
                        os.unlink(entry.name, dir_fd=directory)
                        continue
                    identity = _directory_identity(child_info)
                    child = os.open(entry.name, flags, dir_fd=directory)
                    try:
                        _same_directory(os.fstat(child), identity)
                        empty(child, device)
                        _same_directory(os.stat(entry.name, dir_fd=directory, follow_symlinks=False), identity)
                        os.rmdir(entry.name, dir_fd=directory)
                    finally:
                        os.close(child)
                except FileNotFoundError:
                    continue

    parent = os.open(path.parent, flags)
    try:
        directory = os.open(path.name, flags, dir_fd=parent)
        try:
            info = os.fstat(directory)
            _same_directory(info, expected_identity)
            empty(directory, info.st_dev)
            _same_directory(os.stat(path.name, dir_fd=parent, follow_symlinks=False), expected_identity)
            os.rmdir(path.name, dir_fd=parent)
        finally:
            os.close(directory)
    finally:
        os.close(parent)


def _remove_tree(path: Path, *, expected_identity: tuple[int, int]) -> None:
    if not _WINDOWS and _POSIX_FD_CLEANUP:
        _remove_posix_tree(path, expected_identity)
        return
    _same_directory(path.lstat(), expected_identity)
    if not ordinary_directory(path):
        raise TemporaryStorageError("Scratch root was replaced by a link or reparse point")

    def readonly(function, name, error):
        if isinstance(error, FileNotFoundError):
            return
        target = Path(name)
        if _WINDOWS and isinstance(error, PermissionError):
            # Never follow a link/junction or change the mode of a hardlink.
            info = target.lstat()
            attrs = getattr(info, "st_file_attributes", 0)
            if (stat.S_ISREG(info.st_mode) and info.st_nlink == 1
                    and not attrs & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
                    and not info.st_mode & stat.S_IWRITE):
                target.chmod(info.st_mode | stat.S_IWRITE)
                target.unlink()
                return
        raise error

    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=readonly)
    else:
        # VibeFlow still supports Python 3.10 and 3.11.
        shutil.rmtree(path, onerror=lambda fn, name, exc: readonly(fn, name, exc[1]))


class TemporaryDirectory:
    """Fresh, preflighted directory. Stop all child writers before cleanup."""

    def __init__(self, suffix="", prefix="vf-", dir=None, *, ignore_cleanup_errors=False):
        if (not _COMPONENT.fullmatch(prefix) or not _COMPONENT.fullmatch(suffix)
                or prefix in {".", ".."} or suffix in {".", ".."}):
            raise ValueError("Temporary names must be bounded path components")
        self._ignore = ignore_cleanup_errors
        self._cleaned = False
        parent = Path(dir) if dir is not None else None
        try:
            parent = scratch_root(parent)
            for _ in range(8):
                self.path = parent / (prefix + _unique_name() + suffix)
                try:
                    self.path.mkdir(mode=0o777 if _WINDOWS else 0o700)
                except FileExistsError:
                    continue
                break
            else:
                raise FileExistsError(f"Scratch directory name collisions at {parent}")
            self._identity = _directory_identity(self.path.lstat())
        except OSError as error:
            raise TemporaryStorageError(
                f"Scratch allocation failed at {parent}: {error}; choose an accessible VIBEFLOW_TEMP_ROOT"
            ) from error
        self.name = str(self.path)
        try:
            probe = self.path / ".access-probe"
            with probe.open("xb") as stream:
                stream.write(b"vibeflow-scratch-probe")
                stream.flush()
                os.fsync(stream.fileno())
            moved = probe.with_name(".access-probe-renamed")
            probe.replace(moved)
            if moved.read_bytes() != b"vibeflow-scratch-probe":
                raise OSError("Scratch readback failed")
            moved.unlink()
            child = self.path / ".directory-probe"
            child.mkdir()
            list(child.iterdir())
            child.rmdir()
        except OSError as error:
            try:
                self.cleanup()
            except OSError as cleanup_error:
                warnings.warn(str(cleanup_error), RuntimeWarning, stacklevel=2)
            raise TemporaryStorageError(
                f"Scratch create/read/rename/delete preflight failed: {self.path}: {error}"
            ) from error

    def __enter__(self) -> str:
        return self.name

    def environment(self, base: Mapping[str, str] | None = None) -> dict[str, str]:
        if self._cleaned or not ordinary_directory(self.path):
            raise TemporaryStorageError("Temporary process environment is no longer active")
        result = dict(os.environ if base is None else base)
        for name in ("TEMP", "TMP", "TMPDIR", "VIBEFLOW_TEMP_ROOT"):
            result[name] = self.name
        return result

    def __exit__(self, kind, error, traceback):
        try:
            self.cleanup()
        except TemporaryStorageError as cleanup_error:
            if error is None:
                raise
            if hasattr(error, "add_note"):
                error.add_note(str(cleanup_error))
            warnings.warn(str(cleanup_error), RuntimeWarning, stacklevel=2)

    def cleanup(self) -> None:
        if self._cleaned:
            return
        for attempt in range(6):
            try:
                _remove_tree(self.path, expected_identity=self._identity)
                self._cleaned = True
                return
            except FileNotFoundError:
                # A missing root is already gone, but a missing descendant
                # while the root remains must not be mistaken for success.
                if not self.path.exists() and not self.path.is_symlink():
                    self._cleaned = True
                    return
                error = TemporaryStorageError("Scratch cleanup lost a descendant")
            except OSError as exc:
                error = exc
                if _WINDOWS and getattr(exc, "winerror", None) in {32, 33, 145} and attempt < 5:
                    time.sleep(0.05 * (attempt + 1))
                    continue
            message = f"Temporary directory retained after cleanup failure: {self.path}: {error}"
            if self._ignore:
                warnings.warn(message, RuntimeWarning, stacklevel=2)
                return
            raise TemporaryStorageError(message) from error
