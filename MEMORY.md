# Development memory

## Raster intermediate storage (2026-12-30)

The independent RasterMoves archive cap treats exact tile/stitched intermediate
bitmaps, including valid grouped previews, as disposable; 1 GB decimal by
default. Unknown/explicit non-intermediate workflow roles, final-stage bitmaps
and file assets are preserved. Source-side synthetic History/Receiver tests
exercise automatic cleanup, workflow output reconstruction and concurrent
receipt; actual deployed tray changes are separate.

## Render-preview storage (2026-12-18)

A receiver archived one full PNG per final video frame without eviction.
The retention policy now classifies only explicit full-canvas render-frame
events as disposable previews, keeps sparse checkpoints and the newest frame,
and evicts older previews against a shared budget. Generated image and file
archives stay persistent. Index/path/length checks and interrupted-prune
reconciliation protect unrelated files. Synthetic safety tests and a measured
model-free example accompany the policy; native runtime adoption is separate.

## Popup delivery (2026-12-16)

A bitmap and a generated file could be archived together while a five-second preview went unseen. The Windows tray now presents both channels on one card, tests its position once after showing and allows manual recall. The archive and transport stay unchanged. Offscreen tests simulate display selection and occlusion. Interactive Windows acceptance remains separate.

## Windows discovery (2026-12-16)

- A restricted renderer could bind its named pipe but could not publish in the old profile directory. Five test processes with two different scratch paths successfully registered and cleaned up in the same account Temp subfolder. The restricted host separately denied named-pipe clients and election locks. Registration alone does not establish notification delivery.

## Initial extraction (2026-12-15)

- Source: RasterMoves commit `c4c816f7d024f3b7aac7b59d24c4fba2b16099a9`; extracted protocol, archive, tray, supervisor and workflow reconstruction without changing the legacy wire identity.
- Development/repository hardening adapted from Potbot commit `060dddf16ee5ed57c188d09cb080147891848b59`: `.gitattributes`, temporary storage, pytest isolation, check wrapper and Windows/POSIX regression contracts. Keep local environment recovery and publication gates distinct. The exact reusable rule sources and intentional adaptations are recorded in docs/DEVELOPMENT.md.
- The initial public release must use the distinct `danceflow-vibeflow` distribution; verify availability and ownership before registering or publishing. The existing unrelated `vibeflow` distribution must never be used as a dependency.

## 16 December 2026. Explicit Quit with workflow open

Both Quit controls timed out in the isolated Qt test with history and workflow open. Calling exit(0) from the GUI thread let both controls finish normally, invoke aboutToQuit and release the test archive lock. Desktop confirmation is separate.
