"""Measure automatic preview retention with synthetic images, no live archive."""
import argparse
from io import BytesIO
import json
from pathlib import Path

from PIL import Image

from danceflow_vibeflow.moves_receiver import History
from danceflow_vibeflow.temporary import TemporaryDirectory


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    stream = BytesIO()
    Image.new("RGB", (64, 64), (36, 72, 108)).save(stream, "PNG")
    payload = stream.getvalue()
    values = {}
    with TemporaryDirectory(dir=args.output, prefix="preview-demo-") as scratch:
        for label, enabled in (("Keep every frame", False), ("Automatic cleanup", True)):
            history = History(Path(scratch) / ("bounded" if enabled else "all"))
            history.preview_bytes = 512 * 1024**2 if enabled else 0
            record = {"instance_id": "a" * 32, "pid": 42, "producer": "FrameRudiments"}
            for index in range(128):
                history.put(record, {"schema": 1, "encoding": "png", **record,
                            "sequence": index + 1, "timestamp_ns": index + 1,
                            "width": 64, "height": 64, "canvas": [64, 64],
                            "rect": [0, 0, 64, 64], "job_id": "synthetic-demo",
                            "operation": "render", "stage": "final", "mode": "RGB",
                            "phase": "render-frame", "frame_index": index}, payload)
            count, size = history.stats()
            assert count == len(list(history.images.rglob("*.png")))
            values[label] = {"files": count, "bytes": size}
    assert not Path(scratch).exists()
    assert [v["files"] for v in values.values()] == [128, 4]
    (args.output / "preview-retention.json").write_text(json.dumps(values, indent=2) + "\n")
    bars = []
    for y, (label, value) in zip((90, 170), values.items()):
        width = 400 * value["files"] / 128
        bars.append(f'<text x="20" y="{y}">{label}: {value["files"]} files</text>'
                    f'<rect x="245" y="{y-21}" width="{width}" height="30" fill="#5cc9b6"/>')
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" width="720" height="235" '
           'viewBox="0 0 720 235" role="img" aria-label="128 preview files reduced to 4">'
           '<rect width="720" height="235" fill="#132032"/>'
           '<g fill="white" font-family="sans-serif" font-size="18">'
           '<text x="20" y="35">128 synthetic render frames: measured archive files</text>'
           + ''.join(bars) + '<text x="20" y="220">Video cadence and generated artwork are unchanged.</text>'
           '</g></svg>')
    (args.output / "preview-retention.svg").write_text(svg, encoding="utf-8")
    print(json.dumps(values))


if __name__ == "__main__":
    main()
