
param([string]$ManifestDirectory, [string]$Version)

$ErrorActionPreference = 'Stop'

function Set-WinGetPullOutput {
    param([long]$Number)

    if ($Number -le 0) {
        throw 'Invalid WinGet pull request number'
    }

    if ($env:GITHUB_OUTPUT) {
        "pr_number=$Number" | Out-File $env:GITHUB_OUTPUT -Append -Encoding utf8
        "pr_url=https://github.com/microsoft/winget-pkgs/pull/$Number" | Out-File $env:GITHUB_OUTPUT -Append -Encoding utf8
    }
}

function Get-WinGetGitHubHeaders {
    if ([string]::IsNullOrWhiteSpace($env:WINGET_CREATE_GITHUB_TOKEN)) {
        throw 'WinGet submission token is missing. Configure WINGET_TOKEN or GH_PAT as an Actions repository secret.'
    }

    return @{
        Accept = 'application/vnd.github+json'
        'X-GitHub-Api-Version' = '2022-11-28'
        Authorization = "Bearer $env:WINGET_CREATE_GITHUB_TOKEN"
    }
}

function Get-WinGetGitHubResponse {
    param([string]$Path)

    $headers = Get-WinGetGitHubHeaders

    $response = Invoke-WebRequest `
        -Uri "https://api.github.com/$Path" `
        -Headers $headers `
        -SkipHttpErrorCheck `
        -TimeoutSec 60

    if ($response.StatusCode -notin @(200, 404)) {
        throw "GitHub returned HTTP $($response.StatusCode). Submission stopped; this is not treated as a missing package."
    }

    return $response
}

function Sync-WinGetFork {

    $headers = Get-WinGetGitHubHeaders

    Write-Output 'Identifying GitHub account...'

    $userResponse = Invoke-WebRequest `
        -Uri 'https://api.github.com/user' `
        -Headers $headers `
        -SkipHttpErrorCheck `
        -TimeoutSec 60

    if ($userResponse.StatusCode -ne 200) {
        throw "Could not identify GitHub account (HTTP $($userResponse.StatusCode)). Check your token."
    }

    $user = $userResponse.Content | ConvertFrom-Json

    # Allow an explicit fork owner override.
    $owner = if (-not [string]::IsNullOrWhiteSpace($env:WINGET_FORK_OWNER)) {
        $env:WINGET_FORK_OWNER
    }
    else {
        $user.login
    }

    if ($owner -notmatch '^[A-Za-z0-9_.-]+$') {
        throw 'Invalid WinGet fork owner'
    }

    Write-Output "Checking WinGet fork: $owner/winget-pkgs"

    $forkResponse = Invoke-WebRequest `
        -Uri "https://api.github.com/repos/$owner/winget-pkgs" `
        -Headers $headers `
        -SkipHttpErrorCheck `
        -TimeoutSec 60

    if ($forkResponse.StatusCode -ne 200) {
        throw "Could not locate $owner/winget-pkgs. Check that your fork exists and your token has access."
    }

    $fork = $forkResponse.Content | ConvertFrom-Json

    if (-not $fork.fork -or
        $fork.parent.full_name -ne 'microsoft/winget-pkgs') {
        throw "$owner/winget-pkgs is not a valid fork of microsoft/winget-pkgs."
    }

    $branch = $fork.default_branch

    if ([string]::IsNullOrWhiteSpace($branch)) {
        throw 'Could not determine the default branch of the WinGet fork.'
    }

    Write-Output "Synchronising fork branch: $branch"

    $body = @{
        branch = $branch
    } | ConvertTo-Json -Compress

    $syncResponse = Invoke-WebRequest `
        -Method POST `
        -Uri "https://api.github.com/repos/$owner/winget-pkgs/merge-upstream" `
        -Headers $headers `
        -ContentType 'application/json' `
        -Body $body `
        -SkipHttpErrorCheck `
        -TimeoutSec 120

    if ($syncResponse.StatusCode -ne 200) {

        $details = $syncResponse.Content

        try {
            $errorDetails = $syncResponse.Content | ConvertFrom-Json
            if ($errorDetails.message) {
                $details = $errorDetails.message
            }
        }
        catch {
            # Retain original response content.
        }

        throw "WinGet fork synchronisation failed (HTTP $($syncResponse.StatusCode)): $details"
    }

    $result = $syncResponse.Content | ConvertFrom-Json

    Write-Output "Fork synchronised successfully. Merge type: $($result.merge_type)"
}

function Assert-WinGetManifestMatch {
    param([string]$Expected, [string]$Actual)

    foreach ($field in @(
        'PackageIdentifier',
        'PackageVersion',
        '  InstallerUrl',
        '  InstallerSha256'
    )) {
        $pattern = '(?m)^' + [regex]::Escape($field) + ':\s*([^\r\n]+)\r?$'

        $left = [regex]::Matches($Expected, $pattern)
        $right = [regex]::Matches($Actual, $pattern)

        if (
            $left.Count -ne 1 -or
            $right.Count -ne 1 -or
            $left[0].Groups[1].Value.Trim() -cne $right[0].Groups[1].Value.Trim()
        ) {
            # Hashes are case-insensitive.
            if (
                $field -eq '  InstallerSha256' -and
                $left.Count -eq 1 -and
                $right.Count -eq 1 -and
                $left[0].Groups[1].Value.Trim() -ieq $right[0].Groups[1].Value.Trim()
            ) {
                continue
            }

            throw "An existing WinGet submission differs in $($field.Trim()). Do not replace a published release asset or submit a duplicate version."
        }
    }
}

function Get-WinGetManifestContent {
    param(
        [string]$Repository,
        [string]$Ref,
        [string]$Path
    )

    if (
        $Repository -notmatch '^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$' -or
        $Ref -notmatch '^(master|[a-fA-F0-9]{40})$'
    ) {
        throw 'Unexpected WinGet repository identity'
    }

    $response = Get-WinGetGitHubResponse "repos/$Repository/contents/$($Path)?ref=$Ref"

    if ($response.StatusCode -ne 200) {
        throw 'Existing WinGet submission has no matching installer manifest'
    }

    $metadata = $response.Content | ConvertFrom-Json

    if ($metadata.encoding -ne 'base64') {
        throw 'Unsupported GitHub content encoding'
    }

    return [Text.Encoding]::UTF8.GetString(
        [Convert]::FromBase64String($metadata.content)
    )
}

function Invoke-WinGetSubmission {
    param(
        [string]$Directory,
        [string]$PackageVersion
    )

    if ([string]::IsNullOrWhiteSpace($env:WINGET_CREATE_GITHUB_TOKEN)) {
        throw 'WinGet submission token is missing. Configure WINGET_TOKEN or GH_PAT as an Actions repository secret containing a classic PAT with public_repo scope. GITHUB_TOKEN cannot submit to microsoft/winget-pkgs.'
    }

    if (
        $PackageVersion -notmatch '^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$' -or
        (Split-Path -Leaf $Directory) -cne $PackageVersion
    ) {
        throw 'Manifest folder and release version must agree'
    }

    $package = 'Ghostshadowplays.GhostyTools'

    $manifestPath = "manifests/g/Ghostshadowplays/GhostyTools/$PackageVersion"
    $installerPath = "$manifestPath/$package.installer.yaml"

    $expected = Get-Content `
        -LiteralPath (Join-Path $Directory "$package.installer.yaml") `
        -Raw

    # Check whether the version is already published.
    $existing = Get-WinGetGitHubResponse "repos/microsoft/winget-pkgs/contents/$($manifestPath)?ref=master"

    if ($existing.StatusCode -eq 200) {
        $actual = Get-WinGetManifestContent 'microsoft/winget-pkgs' 'master' $installerPath

        Assert-WinGetManifestMatch $expected $actual

        Write-Output "WinGet already contains $package $PackageVersion with this installer; no duplicate submitted."
        return
    }

    # Check for an existing matching pull request.
    $query = [Uri]::EscapeDataString(
        "repo:microsoft/winget-pkgs is:pr is:open in:title `"$package`" `"$PackageVersion`""
    )

    $search = Get-WinGetGitHubResponse "search/issues?q=$query&per_page=100"

    if ($search.StatusCode -ne 200) {
        throw 'Could not check existing WinGet pull requests'
    }

    $results = $search.Content | ConvertFrom-Json

    if ($results.incomplete_results) {
        throw 'GitHub search results are incomplete; retry before submitting'
    }

    $packagePattern = '(?i)(?<![A-Za-z0-9_.])' + [regex]::Escape($package) + '(?![A-Za-z0-9_.])'
    $versionPattern = '(?<![\d.])' + [regex]::Escape($PackageVersion) + '(?![\d.])'

    foreach ($item in $results.items) {

        if (
            $item.title -match $packagePattern -and
            $item.title -match $versionPattern
        ) {
            $pull = Get-WinGetGitHubResponse "repos/microsoft/winget-pkgs/pulls/$($item.number)"

            if ($pull.StatusCode -ne 200) {
                throw 'Could not inspect the existing WinGet pull request'
            }

            $metadata = $pull.Content | ConvertFrom-Json

            $actual = Get-WinGetManifestContent `
                $metadata.head.repo.full_name `
                $metadata.head.sha `
                $installerPath

            Assert-WinGetManifestMatch $expected $actual

            Set-WinGetPullOutput $item.number

            Write-Output "A matching WinGet submission is already open: $($item.html_url)"
            return
        }
    }

    # Synchronise the fork before attempting submission.
    Sync-WinGetFork

    Write-Output "Submitting $package version $PackageVersion..."

    & wingetcreate.exe submit $Directory `
        --prtitle "New version: $package version $PackageVersion" `
        --no-open |
        Tee-Object -Variable submissionOutput

    if ($LASTEXITCODE -ne 0) {
        throw "wingetcreate submit failed (exit $LASTEXITCODE)"
    }

    $link = [regex]::Match(
        ($submissionOutput -join "`n"),
        'https://github\.com/microsoft/winget-pkgs/pull/(\d+)'
    )

    if ($link.Success) {
        Set-WinGetPullOutput ([long]$link.Groups[1].Value)
    }

    Write-Output "Submitted $package $PackageVersion to microsoft/winget-pkgs. Availability depends on Microsoft's checks and merge."
}

if ($MyInvocation.InvocationName -ne '.') {
    Invoke-WinGetSubmission `
        -Directory $ManifestDirectory `
        -PackageVersion $Version
}
