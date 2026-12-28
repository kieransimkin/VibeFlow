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


## Progress notifications

From VibeFlow 0.3.4, all CUE kinds may include the optional reserved `details.progress` object;
the ordinary schema-1 envelope, transport and archive remain unchanged. The
producer helper also accepts a `progress=` keyword, merged into details. Do
not supply it in both places. A progress event is advisory metadata, never an
approval, job dispatch, authorization or guarantee of delivery.

```python
from uuid import uuid4
from danceflow_vibeflow.cues import publish_cue

operation = uuid4().hex
def report(revision, state, value=None, maximum=None):
    return publish_cue(producer="RasterMoves", kind="render.progress",
                       subject="Synthetic render", summary="Rendering tiles",
                       evidence="measurement" if value is not None else "metadata",
                       progress={"update_id": operation, "revision": revision,
                                 "state": state, "value": value, "maximum": maximum})

report(0, "running")  # indeterminate: unknown amount of work
report(1, "running", 3, 10)
report(2, "completed", 10, 10)
```

The stable opaque ID is exactly 32 lower-case hexadecimal characters; keep it
constant per operation. Revision is an integer from zero through 2^31-1,
increasing for each update. State is `running`, `completed`, `failed`,
`uncertain`, or `cancelled`. Value and maximum must both be null (no measured
progress), or integer 0 <= value <= maximum < 2^31 with positive maximum.
Report only observed progress; no invented estimates or fictitious 100% on
completion. An unmeasured terminal report shows its state, without a fabricated
filled bar. The summary describes the stage, subject identifies the operation,
and producer/kind/update ID isolate it from other notifications. Never include
prompts, credentials, access tokens or other unnecessary private content.

The receiver retains all valid raw CUE observations in the usual account-private
archive and updates one durable snapshot per correlated operation in the same
transaction. An older/duplicate revision or a later update after a terminal
state cannot regress the card. The tray polls changed operation snapshots
separately from coalesced ordinary CUE popups, so progress from multiple
operations is not discarded simply because another CUE arrived. The tray shows
up to 32 recent operation cards; older observations remain in CUE history.
**Open progress notifications** restores recent snapshots after restart or
dismissal, without automatically replaying notification popups on startup.
Paused or disabled CUE popups still receive and archive updates. A missing
terminal report remains explicitly last-reported running, not assumed success;
best-effort IPC still has no delivery guarantee. Progress snapshots begin when
the upgraded receiver receives progress CUEs. Earlier tray releases receive
the schema-1 metadata as ordinary CUE history; users need to upgrade the shared
tray to render progress cards.
