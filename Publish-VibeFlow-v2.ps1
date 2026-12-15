# Requires Git, GitHub CLI (gh auth login), and a configured PyPI Trusted Publisher.
# Run in the VibeFlow checkout on main. Supports Windows PowerShell 5.1 and 7.
[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
$Repo = 'kieransimkin/VibeFlow'
$Version = '0.1.0'
$Tag = "v$Version"

function Invoke-Checked {
    param([string]$Exe, [string[]]$Arguments)
    & $Exe @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "$Exe $($Arguments -join ' ') failed (exit $LASTEXITCODE)."
    }
}
function Read-Checked {
    param([string]$Exe, [string[]]$Arguments)
    return ((Invoke-Checked -Exe $Exe -Arguments $Arguments | Out-String).Trim())
}
function Wait-ForWorkflow {
    param([string]$Commit, [string]$Ref)
    $runId = $null
    # Wait only for registration of a run for this exact commit/ref.
    for ($attempt = 0; $attempt -lt 60; $attempt++) {
        $endpoint = "repos/$Repo/actions/workflows/release.yml/runs?head_sha=$Commit&event=push&per_page=50"
        $response = (Read-Checked gh @('api', $endpoint)) | ConvertFrom-Json
        $run = $response.workflow_runs | Where-Object {
            $_.head_sha -eq $Commit -and $_.head_branch -eq $Ref
        } | Sort-Object created_at -Descending | Select-Object -First 1
        if ($run) { $runId = [string]$run.id; break }
        Start-Sleep -Seconds 5
    }
    if (-not $runId) {
        throw "No release.yml run found for $Commit ($Ref). Check https://github.com/$Repo/actions."
    }
    Write-Host "Watching https://github.com/$Repo/actions/runs/$runId"
    Invoke-Checked gh @('run', 'watch', $runId, '--repo', $Repo, '--exit-status')
}

Get-Command git, gh -ErrorAction Stop | Out-Null
Invoke-Checked gh @('auth', 'status', '--hostname', 'github.com')
$root = Read-Checked git @('rev-parse', '--show-toplevel')
Push-Location -LiteralPath $root
try {
    $remote = Read-Checked git @('remote', 'get-url', 'origin')
    if ($remote -notmatch '^(https://github\.com/|git@github\.com:|ssh://git@github\.com/)kieransimkin/VibeFlow(\.git)?/?$') {
        throw "Wrong repository: origin is $remote; expected $Repo."
    }
    if ((Read-Checked git @('branch', '--show-current')) -ne 'main') { throw 'Switch to main first.' }
    if (Read-Checked git @('status', '--porcelain', '--untracked-files=no')) {
        throw 'Tracked working-tree or staged changes exist. Commit or stash them first.'
    }
    Invoke-Checked git @('pull', '--ff-only', 'origin', 'main')
    if (Read-Checked git @('tag', '--list', $Tag)) { throw "Local tag $Tag already exists; inspect it rather than replacing it." }
    if (Read-Checked git @('ls-remote', '--tags', 'origin', "refs/tags/$Tag")) {
        throw "Remote tag $Tag already exists; inspect its release run rather than replacing it."
    }
    $project = Get-Content -LiteralPath 'pyproject.toml' -Raw
    $module = Get-Content -LiteralPath 'src/danceflow_vibeflow/__init__.py' -Raw
    if ($project -notmatch '(?m)^name\s*=\s*"danceflow-vibeflow"\s*$' -or
        $project -notmatch ('(?m)^version\s*=\s*"' + [regex]::Escape($Version) + '"\s*$') -or
        $module -notmatch ('(?m)^__version__\s*=\s*"' + [regex]::Escape($Version) + '"\s*$')) {
        throw 'Package identity or version declarations do not match the planned release.'
    }
    if (-not (Test-Path -LiteralPath '.github/workflows/release.yml' -PathType Leaf)) { throw 'Release workflow not found.' }
    # Verify the actual main failure was fixed without relaxing the scratch helper's
    # rejection of caller-supplied symlinks and junctions. Resolve only the known
    # built-in /tmp default, which is a system symlink on macOS.
    $files = @('scripts/check.py', 'conftest.py')
    $old = 'Path("/tmp") if os.environ.get("GITHUB_ACTIONS") == "true"'
    $new = 'Path("/tmp").resolve() if os.environ.get("GITHUB_ACTIONS") == "true"'
    $pending = @{}
    foreach ($file in $files) {
        $path = Join-Path $root $file
        $source = [IO.File]::ReadAllText($path)
        if ($source.Contains($old)) {
            if ([regex]::Matches($source, [regex]::Escape($old)).Count -ne 1) { throw "Ambiguous scratch-root code in $file." }
            $pending[$file] = $source.Replace($old, $new)
        } elseif (-not $source.Contains($new)) {
            throw "Scratch-root code in $file has changed. Review it manually; no patch applied."
        }
    }
    # The four IPC tests also choose /tmp directly to keep AF_UNIX paths short.
    # Resolve that known system alias at each call site; do not weaken the helper.
    $ipcFiles = @{
        'tests/test_moves.py' = 1
        'tests/test_moves_supervisor.py' = 2
        'tests/test_moves_tray.py' = 1
    }
    $ipcOld = 'dir="/tmp"'
    $ipcNew = 'dir=Path("/tmp").resolve()'
    foreach ($file in $ipcFiles.Keys) {
        $source = [IO.File]::ReadAllText((Join-Path $root $file))
        $oldCount = [regex]::Matches($source, [regex]::Escape($ipcOld)).Count
        $newCount = [regex]::Matches($source, [regex]::Escape($ipcNew)).Count
        if (($oldCount + $newCount) -ne $ipcFiles[$file]) {
            throw "Unexpected IPC scratch paths in $file; review before publishing."
        }
        if ($oldCount -gt 0) { $pending[$file] = $source.Replace($ipcOld, $ipcNew) }
    }
    foreach ($file in $pending.Keys) {
        [IO.File]::WriteAllText((Join-Path $root $file), $pending[$file], (New-Object System.Text.UTF8Encoding($false)))
    }
    if ($pending.Count -gt 0) {
        Invoke-Checked git @('diff', '--check')
        Invoke-Checked git (@('add', '--') + @($pending.Keys))
        Invoke-Checked git @('commit', '-m', 'Resolve macOS system scratch root in CI and IPC tests')
    }
    $commit = Read-Checked git @('rev-parse', 'HEAD')
    Invoke-Checked git @('push', 'origin', 'HEAD:refs/heads/main')
    Write-Host 'Checking main CI before creating an immutable release tag.'
    Wait-ForWorkflow -Commit $commit -Ref 'main'
    $remoteHead = Read-Checked git @('ls-remote', 'origin', 'refs/heads/main')
    if (($remoteHead -split '\s+')[0] -ne $commit) { throw 'Remote main advanced during CI; rerun against current main.' }
    Invoke-Checked git @('tag', '-a', $Tag, $commit, '-m', "VibeFlow $Tag")
    Invoke-Checked git @('push', 'origin', "refs/tags/$Tag")
    Write-Host "Release tag $Tag pushed. The workflow publishes only after all native builds pass."
    Wait-ForWorkflow -Commit $commit -Ref $Tag
    # Verify the exact public release exists, not merely a successful workflow.
    $published = Invoke-RestMethod -Uri "https://pypi.org/pypi/danceflow-vibeflow/$Version/json" -ErrorAction Stop
    if ($published.info.version -ne $Version -or -not $published.urls) { throw 'PyPI version or distribution files could not be verified.' }
    Invoke-Checked gh @('release', 'view', $Tag, '--repo', $Repo)
    Write-Host "Published: https://pypi.org/project/danceflow-vibeflow/$Version/"
} finally {
    Pop-Location
}
