# Repository, Windows and temporary-storage conventions

The reusable repository hardening is adapted from [Potbot](https://github.com/Synsphere/Potbot/tree/060dddf16ee5ed57c188d09cb080147891848b59), specifically its [.gitattributes](https://github.com/Synsphere/Potbot/blob/060dddf16ee5ed57c188d09cb080147891848b59/.gitattributes), [pytest configuration](https://github.com/Synsphere/Potbot/blob/060dddf16ee5ed57c188d09cb080147891848b59/conftest.py), [test wrapper](https://github.com/Synsphere/Potbot/blob/060dddf16ee5ed57c188d09cb080147891848b59/scripts/Invoke-Tests.ps1), [temporary storage helper](https://github.com/Synsphere/Potbot/blob/060dddf16ee5ed57c188d09cb080147891848b59/src/potbot/tools/temporary.py), [Windows storage contract](https://github.com/Synsphere/Potbot/blob/060dddf16ee5ed57c188d09cb080147891848b59/docs/implementation/14-windows-temporary-storage.md), and [POSIX cleanup contract](https://github.com/Synsphere/Potbot/blob/060dddf16ee5ed57c188d09cb080147891848b59/docs/implementation/s44-posix-temporary-cleanup.md). Potbot's committed tree did not contain AGENTS.md or CONTRIBUTING.md at that revision; VibeFlow's corresponding files combine these verified practices with the existing DanceFlow/RasterMoves contributor contracts. The project-specific Potbot sandbox, model, credential and WSL machinery is not copied.

## Git and reproducible patches

Text is normalized in the index and checked out as LF regardless of core.autocrlf. The catch-all rule precedes explicit CRLF exceptions for Windows command scripts. Binary assets, model formats, native libraries and archives are exempt. Use `git status --short`, `git rev-parse HEAD`, `git diff --check`, and `git check-attr text eol -- <path>` before submitting. Check patches against complete original blobs and record the exact base. Avoid global Git config changes and unrelated line-ending-only diffs.

## Tests and builds

```sh
python -m pip install -e '.[dev]'
python scripts/check.py -- tests/test_repository_hardening.py tests/test_moves.py
python scripts/check.py --full-suite
python scripts/check.py --build
```

```powershell
pwsh ./scripts/Invoke-Tests.ps1 tests/test_repository_hardening.py
pwsh ./scripts/Invoke-Tests.ps1 -FullSuite
```

Use `--full-suite` only intentionally. CI uses `python scripts/check.py --installed --full-suite` after installing the exact artifact. This removes source-path overrides for the installed-wheel qualification. Tests disable real desktop autostart, and use synthetic local images and isolated IPC registries. `VIBEFLOW_TEMP_ROOT` (or `--temp-root` for the wrapper) selects a trusted writable parent. Windows defaults to `%LOCALAPPDATA%/VibeFlow/pytest-tmp`; other local tests use ignored `.test-tmp`, and POSIX GitHub Actions uses short `/tmp` paths to respect Unix-domain-socket limits. Each invocation creates a fresh owned child; an explicit pytest `--basetemp` is treated as a parent, not a directory to delete. The wrapper passes temporary variables only to its child. The pytest configuration isolates process temporary files, basetemp and cache, restores its own environment and removes its exact tree. Never share one run's temporary directory with another worktree.

## Shared storage helper

`danceflow_vibeflow.temporary` implements the same inherited-ACL strategy and bounded cleanup used in Potbot. Windows uses ordinary directory creation instead of `mkdir(0700)` for scratch, preserving inherited access for restricted execution identities. POSIX scratch is mode 0700. A unique compact UUID prevents path collisions. Before any payload, test exclusive write, flush, rename, readback and delete plus child-directory access. No existing ACL is repaired. Failed preflight or cleanup is actionable and names the affected tree. Cleanup retries only transient Windows sharing/lock errors; read-only ordinary files with one link can be made writable only within the owned tree. POSIX descriptor-relative teardown checks directory identity and refuses symlink traversal and cross-device descendants; owner-only directory bits may be restored when needed. Regular file modes and external hardlinks remain unchanged. Older Python versions use their compatible rmtree callback. Stop child writers before cleanup; this is not a security boundary against arbitrary concurrent privileged mutations.

PID descriptors and PNGs use exclusive destination-local scratch files, close before `os.replace`, retry actual collisions only and never delete an unowned name after an allocation failure. Account-private IPC and archive roots are separate from scratch: Windows inherits the user's profile ACL and any explicitly configured root must be private; POSIX enforces owner-only directories. Do not use a shared or world-writable archive parent. No global ACL changes or arbitrary privilege escalation are part of recovery.

Build/packaging processes and test children receive validated temporary environments. Native signing, desktop notification behavior, named pipes and Unix socket operation require actual corresponding platform checks; portable tests do not certify those environments. If a platform check cannot run, record the limitation and leave CI qualification outstanding.
