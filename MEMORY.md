# Development memory

## Initial extraction (2026-12-15)

- Source: RasterMoves commit `c4c816f7d024f3b7aac7b59d24c4fba2b16099a9`; extracted protocol, archive, tray, supervisor and workflow reconstruction without changing the legacy wire identity.
- Development/repository hardening adapted from Potbot commit `060dddf16ee5ed57c188d09cb080147891848b59`: `.gitattributes`, temporary storage, pytest isolation, check wrapper and Windows/POSIX regression contracts. Keep local environment recovery and publication gates distinct. The exact reusable rule sources and intentional adaptations are recorded in docs/DEVELOPMENT.md.
- The initial public release must use the distinct `danceflow-vibeflow` distribution; verify availability and ownership before registering or publishing. The existing unrelated `vibeflow` distribution must never be used as a dependency.
