# VibeFlow

By **[Kieran Simkin](https://kieransimkin.co.uk/)** · [DanceFlow ecosystem](https://kieransimkin.co.uk/danceflow/) · [Repository](https://github.com/kieransimkin/VibeFlow) · [Releases](https://github.com/kieransimkin/VibeFlow/releases) · [Issues](https://github.com/kieransimkin/VibeFlow/issues)

A standalone cross-platform desktop companion for the DanceFlow ecosystem, extracted from RasterMoves. VibeFlow discovers authenticated local bitmap streams, displays image-rich notifications, reconstructs tiled canvases, and navigates registered workflow image trees and world-space coverage. It does not load neural models, use CUDA, upload images, or expose a TCP listener.

## Install

The app and repository are named **VibeFlow**. The Python distribution is `danceflow-vibeflow` (the unrelated `vibeflow` name is already taken), and its import namespace is `danceflow_vibeflow`.

After the initial release is verified:

```sh
python -m pip install danceflow-vibeflow==0.3.4
vibeflow
```

Use `python -m danceflow_vibeflow` as an alternative. For development: `python -m pip install -e '.[dev]'`. For native builds, download the corresponding Windows ZIP, macOS app tar.gz or Linux tar.gz from GitHub Releases, extract the entire archive, and launch VibeFlow. The packages are portable; macOS is ad-hoc signed, not notarized, and Windows is unsigned. Linux requires a compatible Qt desktop and system libraries. No model download is required.

## Generated assets from FrameRudiments and other producers

Video-frame previews now have automatic cleanup: selected frames are kept in
a shared 512 MiB cache, including cleanup of older history on tray startup.
RasterMoves tile and stitched intermediate previews separately share a 1 GB
cache. Final artwork, protected workflow outputs/fragments, original assets and
finished videos remain persistent.
See [retention, configuration and measured example](docs/PREVIEW_RETENTION.md).

VibeFlow 0.2.0 discovers independent named producer sockets in addition to the
legacy RasterMoves socket. FrameRudiments streams generated frames through
`moves` and exact arbitrary file attachments through the new `assets` group.
The tray's **Open generated assets** window shows file name, producer, job,
workflow, media type, size and SHA-256. Files are archived privately; they are
never executed or automatically opened. Large files transfer in 4 MiB chunks,
with acknowledgement, contiguous offsets and final length/hash validation.
An interrupted transfer does not become a completed archive entry.

See [asset transport](docs/ASSETS.md) for the protocol and producer API. The
existing bitmap previews, zoom mosaics and history database remain compatible.\n**Open bitmap history** shows the window immediately and then loads archive\nrows and the selected bitmap preview in the background.

## Pondles from Potbot

A **Pondle** is a completed reasoning-model result, not a CUE discovery or an
operational event. Potbot starts a named, authenticated local Socket.IO producer
and uses the shared tray election. The dedicated `pondles` group carries model,
provider, role, completion time, reported usage and a bounded plain-text result.
Open **Pondles** from the tray menu to read persistent results; notifications
show the model, not private result text. They can be disabled independently.
No provider prompts, hidden thought traces, or execution authority are carried.
See [Pondle protocol and privacy](docs/PONDLES.md). Upgrade/restart the tray to
receive Pondles; older producers and their existing groups remain compatible.

On Windows, bitmap and file alerts share a 15-second card on the screen under the pointer. Hover to keep it open. The tray menu reports the last visibility check. Choose **Show latest bitmap** to reopen a missed image without adding it to history again. See [popup behaviour and troubleshooting](docs/MOVES_TRAY.md#notifications-and-history).

In the tray menu, select **Pause notifications (keep receiving)** to mute popups while still archiving events. Click the checked item again to resume the previous notification mode (**All asset and bitmap notifications** or **Final outputs only**).

## RasterMoves integration and migration

RasterMoves imports the exact released Python package and starts the process-local IPC service at CLI/GUI startup or its first library bitmap operation. All producers share the existing account-wide tray election lock, PID file, authenticated heartbeat and history archive. The existing `moves` schema 1, Windows named-pipe names, Unix sockets, Qt preferences and SQLite history are unchanged. The old RasterMoves tray can coexist during migration without spawning a duplicate; quit it after stopping old producers, then start VibeFlow. Existing `rastermoves.moves` imports continue to work through a compatibility module alias. The new public producer API is `danceflow_vibeflow.moves`.

On Windows, upgrade and restart the tray first. From 0.3.1 all new providers share `%LOCALAPPDATA%\Temp\DanceFlow-IPC` for connection files. Each app instance owns a separate file. The updated tray still finds older producers in their original folder. The tray lock, history and settings stay in place. See [discovery and permissions](docs/MOVES.md).

No PID file means launch a detached VibeFlow. A missed heartbeat for over 60 seconds causes a process-identity check; only a dead/reused PID can be replaced. The running tray is independent of producer lifetimes. Set `VIBEFLOW_EXECUTABLE` to an absolute native VibeFlow executable if preferred. `VIBEFLOW_AUTOSTART=0` prevents headless producers from launching the tray but never disables their own local sockets. The legacy tray-autostart alias `RASTERMOVES_TRAY_AUTOSTART=0` is still supported. The obsolete `VIBEFLOW_MOVES` and `RASTERMOVES_MOVES` settings are ignored. A newly launched tray may miss early frames because discovery is asynchronous and the protocol has no replay.

If a desktop producer runs in a separate Python environment, use the full native
build via an absolute `VIBEFLOW_EXECUTABLE`, or set `VIBEFLOW_PYTHON` to the
absolute path to Python in a dedicated environment with the pinned
`danceflow-vibeflow` package and dependencies installed (not a bare source
checkout). The latter launches in isolated mode, so the producer's model
environment cannot replace the tray's dependencies. Run
`python -I -m danceflow_vibeflow --check-runtime` with that interpreter to
verify it; this does not start the tray or access the archive.

```python
from danceflow_vibeflow.moves import bitmap_job, workflow_scope, publish_bitmap

@bitmap_job("example")
def report(image):
    with workflow_scope("run-001", "root", label="Example", title="Root image"):
        publish_bitmap(image, "final", workflow_role="output")
```

Run `python examples/demo_tray.py` after launching the tray for a model-free IPC demo. See [the wire protocol](docs/MOVES.md) and [the user and developer guide](docs/MOVES_TRAY.md) for fragment geometry, workflow trees, notifications, storage and privacy.

## Repository and contributor conventions

See [CONTRIBUTING.md](CONTRIBUTING.md) and [AGENTS.md](AGENTS.md). VibeFlow adopts Potbot’s reusable Git line-ending/binary policy, Windows inherited-ACL temporary storage, short unique pytest paths, preflighted subprocess environments, bounded cleanup and exact-source patch checks. Use the [development guide](docs/DEVELOPMENT.md) and focused test runner:

```powershell
pwsh ./scripts/Invoke-Tests.ps1 tests/test_repository_hardening.py tests/test_moves.py
```

On any platform, `python scripts/check.py -- tests/test_moves.py` is equivalent. Whole-suite runs require `--full-suite` / `-FullSuite`; release CI qualifies all supported desktop platforms. The current verified state and development history are separated into [MODEL.md](MODEL.md) and [MEMORY.md](MEMORY.md).

## Release pipeline

PRs and pushes build and test a wheel and native applications on Windows, macOS and Linux. A `v<version>` tag matching `pyproject.toml` builds the same immutable source, tests and smoke-tests the installed wheel, and produces versioned native archives plus the wheel, source distribution and SHA-256 checksums. The tagged workflow publishes to PyPI using Trusted Publishing, then creates a GitHub release after all jobs pass. Configure the initial pending trusted publisher for `danceflow-vibeflow`: owner `kieransimkin`, repository `VibeFlow`, workflow `release.yml`, environment `pypi`. Never use the unrelated `vibeflow` PyPI project. See [release checklist](docs/RELEASING.md). Native artifacts are not notarized or authenticode signed.

GPL-3.0-only; extracted from RasterMoves by Kieran Simkin. See [LICENSE](LICENSE).

## Progress notifications

VibeFlow 0.3.4 lets any CUE producer attach a stable progress update ID and report increasing
revisions. The shared tray displays determinate work when a producer measures
a value against a maximum, and an indeterminate bar otherwise. A correlated
card updates in place until a terminal report; use **Open progress
notifications** to inspect recent snapshots after dismissing the popup. Progress
is advisory, not a permission or delivery receipt. Older tray versions still
receive ordinary schema-1 CUEs but require an upgrade for progress cards.
See [CUE progress producer API](docs/CUES.md#progress-notifications).

## CUE discoveries

VibeFlow 0.2 adds a separate `cue` subscription over the same account-private IPC service. PixelCue and other producers can report measurements, model interpretations and discoveries without generating full bitmap attachments. Face CUEs can include a cropped JPEG and model-specific embedding or cluster centroid, displayed in discovery history and face notifications. The tray shows **Open CUE discoveries** and an independent CUE notification toggle. See [CUE protocol](docs/CUES.md) for producer API, limits and compatibility. Restart an older tray after upgrading; existing bitmap-only clients and producers remain compatible.

Use **Quit tray** in bitmap history or **Quit VibeFlow** in the icon menu to exit, even with the workflow viewer open. Closing a window leaves the tray available when the desktop supports it.
