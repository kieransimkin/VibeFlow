# Publish VibeFlow 0.2.0 using its existing CI-gated Trusted Publishing workflow.
# Run from the VibeFlow checkout on main; requires git and authenticated gh.
[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
$Repo = 'kieransimkin/VibeFlow'
$Version = '0.2.0'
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
function Verify-Release {
    $release = (Read-Checked gh @('release', 'view', $Tag, '--repo', $Repo, '--json', 'tagName,isDraft,assets,url')) | ConvertFrom-Json
    if ($release.isDraft -or $release.tagName -ne $Tag) { throw 'The GitHub release is not public.' }
    $names = @($release.assets | ForEach-Object { $_.name })
    foreach ($pattern in @('*.whl', 'danceflow_vibeflow-*.tar.gz', 'VibeFlow-*-windows-*.zip', 'VibeFlow-*-darwin-*.tar.gz', 'VibeFlow-*-linux-*.tar.gz', 'SOURCE.txt', 'SHA256SUMS.txt')) {
        if (-not ($names | Where-Object { $_ -like $pattern })) { throw "GitHub release is missing $pattern" }
    }
    $package = $null
    for ($attempt = 0; $attempt -lt 12; $attempt++) {
        try {
            $package = Invoke-RestMethod -Uri "https://pypi.org/pypi/danceflow-vibeflow/$Version/json" -TimeoutSec 15
            if ($package.info.version -eq $Version -and @($package.urls | Where-Object { $_.packagetype -eq 'bdist_wheel' -and -not $_.yanked }).Count -gt 0 -and @($package.urls | Where-Object { $_.packagetype -eq 'sdist' -and -not $_.yanked }).Count -gt 0) { break }
        } catch { $package = $null }
        Start-Sleep -Seconds 5
    }
    if (-not $package -or $package.info.version -ne $Version -or @($package.urls | Where-Object { $_.packagetype -eq 'bdist_wheel' -and -not $_.yanked }).Count -eq 0 -or @($package.urls | Where-Object { $_.packagetype -eq 'sdist' -and -not $_.yanked }).Count -eq 0) {
        throw 'GitHub release exists, but PyPI wheel and sdist availability could not be verified. Inspect PyPI before retrying publication.'
    }
    Write-Host "Published $Tag" -ForegroundColor Green
    Write-Host $release.url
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
    Invoke-Checked git @('pull', '--ff-only', 'origin', 'main')
    if ((Read-Checked git @('rev-parse', 'HEAD')) -ne (Remote-Main)) { throw 'Local main contains unpushed commits. Review and push those separately.' }
    $project = [IO.File]::ReadAllText((Join-Path $root 'pyproject.toml'))
    $module = [IO.File]::ReadAllText((Join-Path $root 'src/danceflow_vibeflow/__init__.py'))
    if ($project -notmatch '(?m)^name\s*=\s*"danceflow-vibeflow"\s*$' -or
        $project -notmatch ('(?m)^version\s*=\s*"' + [regex]::Escape($Version) + '"\s*$') -or
        $module -notmatch ('(?m)^__version__\s*=\s*"' + [regex]::Escape($Version) + '"\s*$')) {
        throw 'Package name or version declarations do not match the planned release.'
    }
    if (-not (Test-Path -LiteralPath '.github/workflows/release.yml' -PathType Leaf)) { throw 'Release workflow not found.' }
    if (-not (Test-Path -LiteralPath 'src/danceflow_vibeflow/cues.py' -PathType Leaf)) { throw 'CUE implementation missing from main.' }
    # Refuse to move or overwrite any existing release tag.
    if (Read-Checked git @('ls-remote', '--tags', 'origin', "refs/tags/$Tag")) {
        Write-Host "$Tag already exists remotely. Verifying existing publication only; no changes or re-upload."
        Verify-Release
        return
    }
    if (Read-Checked git @('tag', '--list', $Tag)) { throw "Local tag $Tag already exists. Inspect it before releasing." }

    # Fix the exact failing asset-stream test. Resolve only the system /tmp alias;
    # do not weaken the production helper's rejection of arbitrary symlinks.
    $test = 'tests/test_asset_stream.py'
    $path = Join-Path $root $test
    $source = [IO.File]::ReadAllText($path)
    $old = 'dir="/tmp" if os.name != "nt" else None'
    $new = 'dir=Path("/tmp").resolve() if os.name != "nt" else None'
    $oldCount = [regex]::Matches($source, [regex]::Escape($old)).Count
    $newCount = [regex]::Matches($source, [regex]::Escape($new)).Count
    if ($oldCount -eq 1 -and $newCount -eq 0 -and $source.Contains('from pathlib import Path')) {
        $updated = $source.Replace($old, $new).Replace("`r`n", "`n")
        [IO.File]::WriteAllText($path, $updated, (New-Object System.Text.UTF8Encoding($false)))
        Invoke-Checked git @('diff', '--check')
        Invoke-Checked git @('add', '--', $test)
        Invoke-Checked git @('commit', '-m', 'Resolve macOS system scratch root in asset IPC test')
        Invoke-Checked git @('push', 'origin', 'HEAD:refs/heads/main')
    } elseif ($oldCount -eq 0 -and $newCount -eq 1) {
        Write-Host 'macOS asset IPC scratch fix already present.'
    } else {
        throw 'Asset IPC test has changed unexpectedly. Inspect manually; no release tag created.'
    }

    $commit = Read-Checked git @('rev-parse', 'HEAD')
    if ($commit -ne (Remote-Main)) { throw 'Remote main changed; no tag created.' }
    Wait-ForWorkflow -Commit $commit -Ref 'main'
    if ($commit -ne (Remote-Main)) { throw 'Remote main changed during CI; no tag created.' }
    if (Read-Checked git @('ls-remote', '--tags', 'origin', "refs/tags/$Tag")) { throw 'Release tag appeared during CI; no tag created.' }
    Invoke-Checked git @('tag', '-a', $Tag, $commit, '-m', "VibeFlow $Tag - CUE events, face previews and generated assets")
    Invoke-Checked git @('push', 'origin', "refs/tags/$Tag")
    Wait-ForWorkflow -Commit $commit -Ref $Tag
    Verify-Release
} finally {
    Pop-Location
}
