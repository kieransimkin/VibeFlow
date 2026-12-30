# VibeFlow working model

## Observed state

The next source update adds a separate default 1 GB decimal RasterMoves
intermediate tile/stitched cache, including grouped previews without a
protected role. Finals, registered outputs, protected roles and original file
assets stay persistent. Receiver maintenance and same-archive writer
transactions enforce retention; deployment and desktop receipt remain separate.

The 0.3.4 release candidate adds correlated, generic CUE progress cards with
truthful measured or indeterminate progress, durable operation snapshots,
terminal-state handling and a separate reusable tray popup. It retains the
schema-1 envelope and approval semantics. The feature was reviewed in the
merged source; package publication and real desktop deployment are separate
checks.

The 0.3.3 candidate bounds explicitly identified full video-frame previews.
Receipt thins older frames and caps their shared cache; receiver startup and
periodic maintenance handle existing history. Artwork, workflow image trees,
asset attachments, CUEs and Pondles are excluded. See the synthetic measurement
and safety contract in docs/PREVIEW_RETENTION.md. Release and desktop deployment
must be verified separately.

The 0.3.2 desktop UI samples its own Windows popup after display. A positive check means the window occupied at least one of three test points at that instant. Archive acknowledgement, window visibility and human observation remain separate.

The 0.3.1 candidate separates transient Windows producer descriptors from persistent tray election state. The tray reads both generations. Registration is per producer and PID. Receipt still depends on a successful authenticated pipe connection.

Initial version 0.1.0 extracts RasterMoves' live bitmap IPC, history archive, workflow composition, desktop tray and heartbeat supervision. The Python distribution is `danceflow-vibeflow`; the application and canonical repository are VibeFlow. The legacy `moves` schema and per-account registry/history remain compatible. The package does not depend on RasterMoves or neural runtimes.

## Uncertainties and qualification

The standalone package, platform tests and release definitions are prepared. The initial GitHub/PyPI publication and actual Windows/macOS/Linux native build qualification require the first remote CI run. The companion migration patch pins 0.1.0 and must not be merged until that exact release is verified. Do not turn this intended state into a claim of publication. Track evidence in MEMORY.md.

Explicit GUI Quit actions exit the Qt event loop directly. History and workflow retain their ordinary hide-on-close behaviour when a tray is present. A running producer can elect a new tray after exit.
