"""Run focused tests or release builds using a disposable validated scratch root."""
from __future__ import annotations

import argparse
import importlib.util
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def helper():
    # Only the checkout's standard-library helper is loaded here. This works
    # before package installation, and does not add src to child import paths.
    spec = importlib.util.spec_from_file_location("_vibeflow_scratch", ROOT / "src/danceflow_vibeflow/temporary.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--full-suite", action="store_true")
    parser.add_argument("--installed", action="store_true", help="Test the installed wheel, not src/")
    parser.add_argument("--build", action="store_true", help="Build wheel/sdist and run twine check")
    parser.add_argument("--temp-root", type=Path)
    parser.add_argument("pytest_args", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    selection = args.pytest_args
    if selection and selection[0] == "--":
        selection = selection[1:]
    if not (args.build or args.full_suite or selection):
        parser.error("Select focused pytest paths, or explicitly pass --full-suite or --build")
    if args.build and (args.full_suite or selection):
        parser.error("--build is separate from tests")
    root = args.temp_root or (Path(os.environ["VIBEFLOW_TEMP_ROOT"]) if os.environ.get("VIBEFLOW_TEMP_ROOT") else
            Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "VibeFlow" / "pytest-tmp"
            if os.name == "nt" else Path("/tmp").resolve() if os.environ.get("GITHUB_ACTIONS") == "true" else ROOT / ".test-tmp")
    storage = helper()
    owner = storage.TemporaryDirectory(prefix="vf-check-", dir=root)
    with owner as scratch:
        print(f"Scratch preflight passed: {scratch}", flush=True)
        env = owner.environment()
        env.update(VIBEFLOW_AUTOSTART="0", RASTERMOVES_TRAY_AUTOSTART="0", QT_QPA_PLATFORM="offscreen")
        if args.installed:
            env.pop("PYTHONPATH", None)
        else:
            env["PYTHONPATH"] = str(ROOT / "src") + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
        if args.build:
            # Probe the destination as well as subprocess temporary storage.
            with storage.TemporaryDirectory(prefix="vf-build-probe-", dir=ROOT):
                pass
            output = ROOT / "dist"
            if output.exists() and any(output.iterdir()):
                parser.error("dist/ is not empty; move prior artifacts aside before a new build")
            result = subprocess.run([sys.executable, "-m", "build"], cwd=ROOT, env=env).returncode
            if result == 0:
                result = subprocess.run([sys.executable, "-m", "twine", "check", *map(str, sorted(output.glob("*")))], cwd=ROOT, env=env).returncode
        else:
            command = [sys.executable, "-m", "pytest", "-q"]
            if args.installed:
                command += ["-o", "pythonpath="]
            command += ["--basetemp", str(Path(scratch) / "pytest"), *selection]
            if args.full_suite and not selection:
                command.append("tests")
            result = subprocess.run(command, cwd=ROOT, env=env).returncode
    print(f"Scratch cleanup complete: {scratch}", flush=True)
    return result


if __name__ == "__main__":
    raise SystemExit(main())
