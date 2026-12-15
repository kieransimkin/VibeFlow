# Releasing VibeFlow

1. Verify ownership/availability of the `danceflow-vibeflow` PyPI distribution. Configure a PyPI pending trusted publisher for `kieransimkin/VibeFlow`, `release.yml`, environment `pypi`; create that environment in GitHub. No API token is needed. Do not use the unrelated `vibeflow` distribution.
2. Run `python -m pip install -e '.[dev]'` and `python scripts/check.py --full-suite`. Use a desktop session for a manual popup check and the synthetic demo. CI tests named pipes on Windows and Unix sockets on macOS/Linux, with Qt offscreen smoke tests.
3. Update both version declarations (`pyproject.toml` and `src/danceflow_vibeflow/__init__.py`), changelog and documentation together. Push the reviewed main commit. Wait for green CI before tagging it.
4. Tag exactly `v<version>` and push the tag. The release workflow checks source identity and builds wheel/sdist and native packages, validates all three desktop builds, publishes the wheel/sdist to PyPI with OIDC and publishes immutable GitHub assets. Existing public releases are never overwritten. Review workflow results, checksums, PyPI version and download links.
5. Only after verifying the released version is available, update the exact dependency pin in RasterMoves and release RasterMoves normally. Do not point RasterMoves at a moving branch or install packages during renderer startup. For local integration testing before publication, explicitly install the locally built VibeFlow wheel before installing RasterMoves.

CI native packages are unsigned on Windows and ad-hoc signed on macOS. A future signed/notarized release requires the appropriate credentials and signing policy. Do not claim that the package is signed or that builds passed until the actual workflow results establish it.
