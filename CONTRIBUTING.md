# Contributing to VibeFlow

Thank you for helping improve [DanceFlow](https://kieransimkin.co.uk/danceflow/). These rules apply equally to human contributors and coding agents; [AGENTS.md](AGENTS.md) is the detailed operating contract.

1. Discuss substantial changes in an [issue](https://github.com/kieransimkin/VibeFlow/issues), identify the exact base revision, and preserve unrelated changes. Work on a focused branch or worktree. Read complete source and tests; never prepare a patch against truncated or guessed contents.
2. Install the development package with `python -m pip install -e '.[dev]'`. Run `python scripts/check.py -- tests/test_moves.py tests/test_repository_hardening.py` (or `pwsh ./scripts/Invoke-Tests.ps1 tests/test_moves.py tests/test_repository_hardening.py`). Use the preflighted temp wrapper instead of global ACL or environment workarounds. See [development and Windows storage](docs/DEVELOPMENT.md).
3. Add tests for the affected behavior; keep binary fixtures synthetic, small and documented. Update README, affected docs, examples and changelog. Preserve the stable IPC schema, archive and startup contract unless a deliberate migration is documented. Never commit live archives or credentials.
4. Inspect the complete diff, run `git diff --check`, verify patch application on the exact base and report the commands/results. Explain limitations, platform checks not run and any remaining manual acceptance. Do not mark skipped tests as successful.
5. Open a [pull request](https://github.com/kieransimkin/VibeFlow/pulls) with the base SHA, purpose, affected interfaces, tests, package/version compatibility and evidence. Keep changes focused, preserve reviewed history and allow CI to run without bypassing gates.

Maintainers follow [release instructions](docs/RELEASING.md) and verify each publishing destination. A merge is not a release, and a release is not a deployment. Published assets are immutable. Contributions are under the repository's [GPL-3.0-only license](LICENSE); preserve third-party notices and attribution. Report security/privacy problems responsibly without publishing secrets or private images.
