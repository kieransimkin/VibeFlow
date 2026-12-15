"""Build and archive the native tray app; run on the destination platform."""
from pathlib import Path
import os
import importlib.metadata
import json
import plistlib
import platform
import shutil
import subprocess
import sys
import tarfile


ROOT = Path(__file__).resolve().parents[1]


def main():
    dist = ROOT / "dist-native"
    work = ROOT / "build-native"
    work.mkdir(parents=True, exist_ok=True)
    dist.mkdir(parents=True, exist_ok=True)
    excluded = [arg for name in ("torch", "torchvision", "onnxruntime", "spandrel", "diffusers",
                                 "transformers", "peft", "gguf", "av", "tkinter")
                for arg in ("--exclude-module", name)]
    from danceflow_vibeflow.temporary import TemporaryDirectory
    owner = TemporaryDirectory(prefix="vf-native-", dir=work)
    with owner:
        subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--windowed",
                    "--name", "VibeFlow", "--osx-bundle-identifier", "uk.co.kieransimkin.vibeflow", "--distpath", str(dist), "--workpath", str(work),
                    "--specpath", str(work), "--collect-submodules", "socketio",
                    "--collect-submodules", "engineio", "--hidden-import", "engineio.async_drivers.aiohttp",
                    "--collect-data", "danceflow_vibeflow",
                    *excluded, str(ROOT / "packaging" / "tray_main.py")], check=True, cwd=ROOT, env=owner.environment())
    if sys.platform == "darwin":
        bundle = dist / "VibeFlow.app"
        plist = bundle / "Contents" / "Info.plist"
        data = plistlib.loads(plist.read_bytes())
        data["LSUIElement"] = True  # menu-bar agent, no separate Dock icon
        plist.write_bytes(plistlib.dumps(data))
        binary = bundle / "Contents" / "MacOS" / "VibeFlow"
    else:
        bundle = dist / "VibeFlow"
        binary = bundle / ("VibeFlow.exe" if os.name == "nt" else "VibeFlow")
    # Preserve third-party licence notices and identify the installed build inputs.
    # PyInstaller may leave metadata out of the frozen runtime; copy notices beside
    # the executable/bundle, including the corresponding project metadata.
    notices = (bundle / "Contents" / "Resources" / "licenses" if sys.platform == "darwin"
               else bundle / "licenses")
    notices.mkdir(parents=True, exist_ok=True)
    shutil.copy2(ROOT / "LICENSE", notices / "VibeFlow-LICENSE")
    shutil.copy2(ROOT / "THIRD_PARTY_NOTICES.md", notices / "THIRD_PARTY_NOTICES.md")
    inventory = []
    for distribution in importlib.metadata.distributions():
        name = distribution.metadata.get("Name")
        if not name:
            continue
        target = notices / name.replace("/", "_").replace("\\", "_")
        for item in distribution.files or ():
            parts = item.parts
            if not any(part.endswith(".dist-info") for part in parts):
                continue
            if not any(part.lower().startswith(("license", "licence", "copying", "notice")) for part in parts) and item.name != "METADATA":
                continue
            source = distribution.locate_file(item)
            if source.is_file():
                destination = target.joinpath(*parts)
                if not destination.resolve().is_relative_to(target.resolve()):
                    raise ValueError("Unsafe distribution metadata path")
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, destination)
        inventory.append({"name": name, "version": distribution.version})
    (notices / "COMPONENTS.json").write_text(json.dumps(sorted(inventory, key=lambda d: d["name"].lower()), indent=2), encoding="utf-8")
    if sys.platform == "darwin":
        subprocess.run(["codesign", "--force", "--deep", "--sign", "-", str(bundle)], check=True)
    # Exercise the frozen application, including its Qt platform plugin, without
    # writing to the user's normal archive or needing a real desktop session.
    from PIL import Image
    import base64
    import struct
    from io import BytesIO
    import time
    from danceflow_vibeflow.moves_receiver import History
    with TemporaryDirectory(prefix="vf-tray-smoke-", dir=work) as scratch:
        history = History(Path(scratch) / "archive")
        record = {"pid": 1, "instance_id": "a" * 32}
        stream = BytesIO()
        Image.new("RGB", (32, 24), "blue").save(stream, "PNG")
        history.put(record, {**record, "schema": 1, "sequence": 1, "timestamp_ns": time.time_ns(),
                             "encoding": "png", "width": 32, "height": 24, "mode": "RGB",
                             "canvas": [32, 24], "rect": [0, 0, 32, 24], "job_id": "synthetic",
                             "stage": "final", "operation": "packaging-smoke"}, stream.getvalue())
        face = BytesIO()
        Image.new("RGB", (32, 24), "green").save(face, "JPEG")
        cue_record = {"pid": 1, "instance_id": "b" * 32, "producer": "PixelCue"}
        history.put_cue(cue_record, {**cue_record, "schema": 1, "sequence": 1, "timestamp_ns": time.time_ns(),
                                 "kind": "face.detected", "subject": "synthetic", "evidence": "interpretation",
                                 "summary": "Synthetic face CUE", "details": {
                                     "face_preview": {"mime_type": "image/jpeg", "width": 32, "height": 24,
                                         "data": base64.b64encode(face.getvalue()).decode("ascii")},
                                     "face_embedding": {"encoding": "f64le-base64", "model": "fixture",
                                         "dimensions": 2, "role": "sample",
                                         "data": base64.b64encode(struct.pack("<2d", 0.25, -0.5)).decode("ascii")}}})
        pondle_record = {"pid": 1, "instance_id": "c" * 32, "producer": "Potbot"}
        history.put_pondle(pondle_record, {**pondle_record, "schema": 1, "sequence": 1,
                            "timestamp_ns": time.time_ns(), "completed_ns": time.time_ns(),
                            "kind": "reasoning.result", "result_id": "d" * 32, "provider": "fixture",
                            "model": "fixture-reasoner", "role": "reasoning", "source": "hosted",
                            "text": "Synthetic Pondle result", "truncated": False,
                            "usage": {"input_tokens": 4, "output_tokens": 3}})
        subprocess.run([str(binary), "--check-runtime"], check=True, timeout=30)
        subprocess.run([str(binary), "--history-dir", str(history.root), "--smoke-test", "--show-history"],
                       env={**os.environ, "QT_QPA_PLATFORM": "offscreen"}, check=True, timeout=60)
    from danceflow_vibeflow import __version__
    output = dist / f"VibeFlow-{__version__}-{platform.system().lower()}-{platform.machine().lower()}"
    if os.name == "nt":
        shutil.make_archive(str(output), "zip", root_dir=dist, base_dir=bundle.name)
    else:
        # Tar retains executable modes and macOS bundle/framework symlinks.
        with tarfile.open(str(output) + ".tar.gz", "w:gz") as archive:
            archive.add(bundle, arcname=bundle.name)
    print(f"Tray artifact built: {output}")


if __name__ == "__main__":
    main()
