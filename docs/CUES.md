# CUE discoveries (schema 1)

A CUE is a bounded JSON observation, not a command or a bitmap. Use the same authenticated process registry and `subscribe`/`unsubscribe` messages with the literal group `cue`; event name `cue`, one JSON argument, ACK `{"ok": true}` after SQLite commit. Bitmap group `moves` and generated-file group `assets` remain unchanged. The descriptor advertises `cue` in `capabilities`; old descriptors omit the group. The tray subscribes only when advertised. Old trays ignore CUEs. Restart the account-wide tray using 0.2.0 or later to receive them.

```python
from danceflow_vibeflow.cues import publish_cue, flush_cues
publish_cue(producer="PixelCue", kind="tags", subject="sample.png",
            evidence="interpretation", summary="2 model tags",
            details={"tags": ["blue", "square"]})
flush_cues(timeout=3)  # optional bounded drain on CLI exit
```

Content fields are producer, kind, subject, evidence (`metadata`, `measurement`, `interpretation`, `cached`), summary and JSON details. VibeFlow adds schema, PID, instance ID, sequence and timestamp_ns. Ordinary content is limited to 12 KiB; face CUE content to 64 KiB (ordinary metadata still 12 KiB); queue depth 512. A separate daemon dispatcher starts the existing named local service for the given producer (e.g. `PixelCue-<PID>`) and gives the first tray subscription up to 8 seconds. Callers never wait on IPC; events may be dropped when full, disconnected or exiting. No replay or delivery guarantee. Receiver validates identity and persists only validated data in a separate `cues` table in the existing private history DB. CUEs are not images and never enter bitmap composition. No network listener or credentials in content. Face CUEs intentionally carry local biometric vectors and cropped previews. Never send secrets or unnecessary private source data. Keep the archive private; producer opt-out is recommended for sensitive scans. Disable CUE publishing with `VIBEFLOW_CUES=0`; the tray toggle suppresses popups without suppressing the archive. Bursts coalesce popups, not received history rows.

## Face discoveries

`face.detected` may include `details.face_embedding` with `encoding: "f64le-base64"`, `dimensions` (1–4096), `model`, `role: "sample"`, and `data` (canonical base64 of little-endian IEEE 754 binary64 values). `face.cluster` uses `role: "centroid"`. Non-finite values and mismatched dimensions/roles are rejected. `details.face_preview` contains `mime_type: "image/jpeg"`, `width`, `height` (1–192), and `data` (canonical base64, at most 12 KiB decoded). The receiver validates the JPEG and vector before archiving. Neither attachment is required; when missing, the detection remains a valid metadata CUE. The tray shows a face thumbnail in the list and a larger selected preview, offers explicit copying of the complete decoded vector, and shows a non-focus-stealing face popup (independent of bitmap popups). Face previews take priority within coalesced notification bursts. The JPEG and vector are saved together in the CUE JSON, not in bitmap composition or the generated-asset archive. The vectors are similarity evidence, not verified identity.
