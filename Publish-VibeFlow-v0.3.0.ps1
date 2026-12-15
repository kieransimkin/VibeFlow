# Publish VibeFlow 0.3.0 using its existing CI-gated Trusted Publishing workflow.
# Run from the VibeFlow checkout on main; requires git and authenticated gh.
[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
$Repo = 'kieransimkin/VibeFlow'
$Version = '0.3.0'
$Tag = "v$Version"
$Workflow = 'release.yml'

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
    $run = $null
    $endpoint = "repos/$Repo/actions/workflows/$Workflow/runs?head_sha=$Commit&event=push&per_page=50"
    for ($attempt = 0; $attempt -lt 60; $attempt++) {
        $response = (Read-Checked gh @('api', $endpoint)) | ConvertFrom-Json
        $run = $response.workflow_runs | Where-Object {
            $_.head_sha -eq $Commit -and $_.head_branch -eq $Ref
        } | Sort-Object created_at -Descending | Select-Object -First 1
        if ($run) { break }
        Start-Sleep -Seconds 5
    }
    if (-not $run) { throw "No push workflow found for $Commit ($Ref). Inspect https://github.com/$Repo/actions" }
    $id = [string]$run.id
    Write-Host "Checking https://github.com/$Repo/actions/runs/$id"
    if ($run.status -ne 'completed') {
        Invoke-Checked gh @('run', 'watch', $id, '--repo', $Repo, '--exit-status')
    }
    $result = (Read-Checked gh @('api', "repos/$Repo/actions/runs/$id")) | ConvertFrom-Json
    if ($result.status -ne 'completed' -or $result.conclusion -ne 'success' -or $result.head_sha -ne $Commit) {
        throw "CI is not green for $Commit ($Ref): $($result.conclusion). No further release action taken. https://github.com/$Repo/actions/runs/$id"
    }
    # A successful run alone is insufficient if a required job was skipped.
    $jobResponse = (Read-Checked gh @('api', "repos/$Repo/actions/runs/$id/jobs?per_page=100&filter=latest")) | ConvertFrom-Json
    $required = @('python-dist', 'native (windows-latest)', 'native (macos-latest)', 'native (ubuntu-latest)')
    if ($Ref -eq $Tag) { $required += @('pypi', 'github-release') }
    foreach ($name in $required) {
        $jobs = @($jobResponse.jobs | Where-Object { $_.name -eq $name })
        if ($jobs.Count -ne 1 -or $jobs[0].conclusion -ne 'success') {
            throw "Required job '$name' did not succeed in run $id."
        }
    }
}
function Remote-Main {
    $line = Read-Checked git @('ls-remote', '--exit-code', 'origin', 'refs/heads/main')
    return ($line -split '\s+')[0]
}
function Remote-TagCommit {
    # Read the peeled commit for annotated tags, or the direct ref for lightweight tags.
    $lines = Read-Checked git @('ls-remote', '--tags', 'origin', "refs/tags/$Tag", "refs/tags/${Tag}^{}")
    if (-not $lines) { return $null }
    $direct = $null
    $peeled = $null
    foreach ($line in ($lines -split '\r?\n')) {
        $parts = $line -split '\s+', 2
        if ($parts.Count -ne 2) { continue }
        if ($parts[1] -eq "refs/tags/$Tag") { $direct = $parts[0] }
        if ($parts[1] -eq "refs/tags/${Tag}^{}") { $peeled = $parts[0] }
    }
    if ($peeled) { return $peeled }
    if ($direct) { return $direct }
    throw "Could not interpret the remote $Tag ref."
}
function Verify-Release {
    $release = (Read-Checked gh @('api', "repos/$Repo/releases/tags/$Tag")) | ConvertFrom-Json
    if ($release.draft -or $release.prerelease -or $release.tag_name -ne $Tag) {
        throw 'The GitHub release is not a public stable release.'
    }
    $wheel = "danceflow_vibeflow-$Version-py3-none-any.whl"
    $sdist = "danceflow_vibeflow-$Version.tar.gz"
    $required = @($wheel, $sdist, "VibeFlow-$Version-windows-amd64.zip", "VibeFlow-$Version-darwin-arm64.tar.gz", "VibeFlow-$Version-linux-x86_64.tar.gz", 'SOURCE.txt', 'SHA256SUMS.txt')
    foreach ($name in $required) {
        $assets = @($release.assets | Where-Object { $_.name -eq $name -and $_.state -eq 'uploaded' -and $_.size -gt 0 })
        if ($assets.Count -ne 1) { throw "GitHub release is missing the expected asset: $name" }
    }
    # PyPI availability may lag briefly behind a successful publishing job.
    $package = $null
    $verified = $false
    for ($attempt = 0; $attempt -lt 12; $attempt++) {
        try {
            $package = Invoke-RestMethod -Uri "https://pypi.org/pypi/danceflow-vibeflow/$Version/json" -TimeoutSec 15
            $verified = ($package.info.version -eq $Version -and
                @($package.urls | Where-Object { $_.filename -eq $wheel -and $_.packagetype -eq 'bdist_wheel' -and -not $_.yanked }).Count -eq 1 -and
                @($package.urls | Where-Object { $_.filename -eq $sdist -and $_.packagetype -eq 'sdist' -and -not $_.yanked }).Count -eq 1)
            if ($verified) { break }
        } catch { $package = $null }
        Start-Sleep -Seconds 5
    }
    if (-not $verified) { throw 'GitHub release exists, but PyPI wheel and sdist availability could not be verified. Do not recreate the tag.' }
    foreach ($name in @($wheel, $sdist)) {
        $asset = @($release.assets | Where-Object { $_.name -eq $name })[0]
        $file = @($package.urls | Where-Object { $_.filename -eq $name })[0]
        if ($asset.digest -ne ('sha256:' + $file.digests.sha256)) {
            throw "GitHub and PyPI SHA-256 digests do not match or are missing: $name"
        }
    }
    Write-Host "Published and verified $Tag" -ForegroundColor Green
    Write-Host $release.html_url
    Write-Host "https://pypi.org/project/danceflow-vibeflow/$Version/"
}

Get-Command git, gh -ErrorAction Stop | Out-Null
Invoke-Checked gh @('auth', 'status', '--hostname', 'github.com')
$root = Read-Checked git @('rev-parse', '--show-toplevel')
Push-Location -LiteralPath $root
try {
    $remote = Read-Checked git @('remote', 'get-url', 'origin')
    if ($remote -notmatch '^(https://github\.com/|git@github\.com:|ssh://git@github\.com/)kieransimkin/VibeFlow(\.git)?/?$') { throw "Wrong repository: $remote" }
    if ((Read-Checked git @('branch', '--show-current')) -ne 'main') { throw 'Switch to main first.' }
    if (Read-Checked git @('status', '--porcelain', '--untracked-files=no')) { throw 'Commit or stash tracked changes first.' }

    # If an earlier invocation already pushed this tag, resume monitoring its
    # exact commit; never delete, move, force-push or re-publish a release.
    $existing = Remote-TagCommit
    if ($existing) {
        Write-Host "$Tag already exists at $existing. Resuming verification only."
        Wait-ForWorkflow -Commit $existing -Ref $Tag
        Verify-Release
        return
    }

    Invoke-Checked git @('pull', '--ff-only', 'origin', 'main')
    $commit = Read-Checked git @('rev-parse', 'HEAD')
    if ($commit -ne (Remote-Main)) { throw 'Local main contains unpushed commits or remote main advanced. Review and synchronize first.' }
    $project = [IO.File]::ReadAllText((Join-Path $root 'pyproject.toml'))
    $module = [IO.File]::ReadAllText((Join-Path $root 'src/danceflow_vibeflow/__init__.py'))
    if ($project -notmatch '(?m)^name\s*=\s*"danceflow-vibeflow"\s*$' -or
        $project -notmatch ('(?m)^version\s*=\s*"' + [regex]::Escape($Version) + '"\s*$') -or
        $module -notmatch ('(?m)^__version__\s*=\s*"' + [regex]::Escape($Version) + '"\s*$')) {
        throw 'Package identity or version declarations do not match 0.3.0.'
    }
    foreach ($path in @('.github/workflows/release.yml', 'src/danceflow_vibeflow/pondles.py', 'src/danceflow_vibeflow/pondle_ui.py', 'tests/test_pondles.py', 'src/danceflow_vibeflow/cues.py', 'src/danceflow_vibeflow/asset_stream.py')) {
        if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { throw "Required release source missing: $path" }
        Invoke-Checked git @('ls-files', '--error-unmatch', '--', $path) | Out-Null
    }
    Write-Host "Qualifying exact main commit $commit"
    Wait-ForWorkflow -Commit $commit -Ref 'main'
    if ($commit -ne (Remote-Main) -or $commit -ne (Read-Checked git @('rev-parse', 'HEAD'))) {
        throw 'main changed during CI; no tag created. Rerun after reviewing the new commit.'
    }
    if (Read-Checked git @('status', '--porcelain', '--untracked-files=no')) { throw 'Tracked files changed during CI; no tag created.' }
    $existing = Remote-TagCommit
    if ($existing) {
        if ($existing -ne $commit) { throw "$Tag appeared at a different commit during CI; refusing to alter it." }
        Wait-ForWorkflow -Commit $existing -Ref $Tag
        Verify-Release
        return
    }
    if (Read-Checked git @('tag', '--list', $Tag)) {
        $localTagCommit = Read-Checked git @('rev-parse', "refs/tags/${Tag}^{commit}")
        if ($localTagCommit -ne $commit) { throw "Local $Tag points at a different commit. Inspect it manually; no tag changed." }
        Write-Host "Reusing existing local $Tag at the verified commit."
    } else {
        Invoke-Checked git @('tag', '-a', $Tag, $commit, '-m', "VibeFlow $Tag - Potbot Pondles and animated tray")
    }
    Invoke-Checked git @('push', 'origin', "refs/tags/$Tag")
    if ((Remote-TagCommit) -ne $commit) { throw 'Remote tag does not resolve to the qualified commit.' }
    Wait-ForWorkflow -Commit $commit -Ref $Tag
    Verify-Release
} finally {
    Pop-Location
}
