# Changelog

## Unreleased

- Automatically bound RasterMoves tile/stitched intermediate preview history to 1 GB independently of the existing video-preview cache. Retain the newest intermediate, final bitmaps, protected workflow images and original assets. Clean old history at receiver startup and during receipt, with transactional archive checks and no producer or wire changes.

## 0.3.4

- Add reusable, correlated CUE progress notifications. Producers can report measured or indeterminate progress and terminal status; the shared tray updates one card per operation, retains its latest snapshot across tray restarts and does not treat progress as approval.

## 0.3.3

- Automatically thin disposable full video-frame previews and cap their shared cache at 512 MiB. Clean existing previews at receiver startup, during receipt and periodically; preserve generated artwork, workflow images and all file assets.
- Add a tray-process budget setting and explicit opt-out, safe path/length checks, locked-file retry and interrupted-cleanup index recovery. No render, source media or wire-schema change is required.

## 0.3.2

- Show Windows bitmap and generated-file alerts together on the pointer display for 15 seconds. Check visibility and reposition once if hidden or covered.
- Add **Show latest bitmap** and the explicit launch option `--preview-latest` to review a saved image without re-sending it.

## 0.3.1

- Fix both Quit actions when the workflow viewer is open.

- Share a single profile-local Windows connection folder across DanceFlow producers, including jobs that change their temporary paths. The updated tray also discovers earlier versions.

- Always register producer sockets. Headless mode still suppresses tray autostart, and notification and event-type controls are unchanged.

## 0.3.0

- Add Potbot Pondles: independent authenticated reasoning-result subscription, persistent history, plain-text viewer, coalesced notifications and native packaging smoke coverage.
- Preserve the animated tray icon and all existing CUE, bitmap and generated-asset channels.

## 0.2.0

- Add authenticated local CUE discovery events, a bounded asynchronous publisher, separate durable metadata history and coalesced desktop notifications. Face CUEs include bounded cropped JPEG previews and complete finite embeddings or cluster centroids, with preview history and face popups. Existing bitmap and asset channels remain compatible.

- Discover independent named producer sockets while retaining legacy RasterMoves discovery.
- Transfer arbitrary generated file and in-memory assets in acknowledged chunks; validate length and SHA-256 before committing.
- Add private generated-asset history, notifications and producer/frame identity.

## 0.1.0

- Extract RasterMoves' workflow-aware desktop monitor, bitmap transport, archive, image compositor, tree UI and heartbeat supervisor into VibeFlow.
- Preserve schema 1 and the original local registry, history, settings, process election and producer API compatibility.
- Independently build and release the Python package and native Windows, macOS and Linux applications.
- Adopt Potbot-derived Git normalization, contributor/agent guidance, preflighted Windows and POSIX scratch, pytest isolation and native-build environment checks.
