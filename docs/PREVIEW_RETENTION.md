# Automatic render-preview cleanup

VibeFlow treats full video-frame previews as a disposable cache. A long render
can otherwise save a second image sequence alongside its finished video.

![Synthetic archive measurement before and after automatic cleanup](media/preview-retention.svg)

*Actual synthetic measurement from `examples/preview_retention.py`. This chart
measures archive files; it is not a screenshot or evidence of desktop receipt.*

## Default behaviour

The receiver cleans existing render previews on startup, once a minute while
idle, and during receipt after eight video frames or 64 MiB of new previews.
It keeps the first, latest and every 60th frame in each job, then removes the
oldest remaining previews to fit a shared **512 MiB** cache budget. At the
budget limit an older job can lose all its cached previews. The newest preview
is always kept, even when that one image exceeds a custom smaller budget.
Between passes the cache can temporarily exceed the target by a receipt burst.
This changes saved preview history, not render cadence, the video or its source.

Only FrameRudiments events with `phase=render-frame`,
`stage=final`, a nonnegative integer `frame_index`, and full-canvas placement
qualify. Job labels such as `bitmap`, `cli` or `render` do not change this
classification; older producers use all of these. Registered workflow images
never qualify. Generated artwork, zoom
tiles, workflow fragments, arbitrary file attachments, finished videos, CUEs
and Pondles remain persistent and are not included in this cache budget.
Those other archives still need their own storage planning.

Set `VIBEFLOW_RENDER_PREVIEW_MIB` in the **tray process's** environment to a
different nonnegative integer budget. `0` explicitly disables automatic preview
cleanup and retains every received frame. Invalid values fail rather than
silently selecting a more aggressive policy. Restart the tray after changing
the setting. Producer settings alone do not update an already running tray.

## Safety and recovery

Cleanup uses indexed metadata; it never recursively scans a project or follows
producer-supplied source paths. A removable file must have the exact archive
path implied by its instance and sequence and unchanged recorded length.
Redirected directories, symbolic links and Windows reparse points are refused.
Locked/changed files keep their rows and are retried; errors are visible in the
receiver status. A file is unlinked before deleting its row. If interrupted in
between, the next pass reconciles that missing preview. No global ACL change,
external command, model operation or scheduled task is needed.

Acknowledgement still follows PNG and index commit. Housekeeping failure does
not incorrectly report an already saved frame as a failed transfer. Popup
coalescing remains independent of archive retention. An old history selection
may expire from this cache; original generated file attachments remain in
**Open generated assets**.

## Reproduce without models or private media

```sh
python examples/preview_retention.py --output preview-evidence
python scripts/check.py -- tests/test_preview_retention.py
```

The example creates a private disposable synthetic archive, compares opt-out
history with default automatic receipt, writes JSON and an SVG measurement,
and verifies cleanup of its scratch tree. It changes no real user archive.
Screenshots and video are omitted here because this filesystem policy has no
new UI or animated behaviour; the measured chart and regression results show
the relevant outcome directly.
