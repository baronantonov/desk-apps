[CmdletBinding()]
param(
    [switch]$Local,
    [string]$ProjectDir = ""
)

$ErrorActionPreference = "Stop"

$RepoUrl = if ($env:DESK_APPS_REPO) { $env:DESK_APPS_REPO.TrimEnd("/") } else { "https://github.com/baronantonov/desk-apps" }
$DeskAppsHome = if ($env:DESK_APPS_HOME) { $env:DESK_APPS_HOME } else { Join-Path $env:USERPROFILE ".desk-apps" }

function Refresh-UserPath {
    $LocalBin = Join-Path $env:USERPROFILE ".local\bin"
    $CargoBin = Join-Path $env:USERPROFILE ".cargo\bin"
    foreach ($Dir in @($LocalBin, $CargoBin)) {
        if ((Test-Path $Dir) -and ($env:PATH -notlike "*$Dir*")) {
            $env:PATH = "$Dir;$env:PATH"
        }
    }
}

Refresh-UserPath

Write-Host "[1/5] Checking uv..."
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Write-Host "Installing uv..."
    powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
    Refresh-UserPath
}

$TempDir = $null
$ScriptDir = if ($PSScriptRoot) { $PSScriptRoot } else { (Get-Location).Path }

try {
    if ($Local) {
        if (-not (Test-Path (Join-Path $ScriptDir "shelf-app")) -or -not (Test-Path (Join-Path $ScriptDir "skills\install-as-app"))) {
            throw "-Local specified, but shelf-app/ or skills/install-as-app/ not found in $ScriptDir"
        }
        $SourceRoot = $ScriptDir
    }
    elseif ((Test-Path (Join-Path $ScriptDir "shelf-app")) -and (Test-Path (Join-Path $ScriptDir "skills\install-as-app")) -and (Test-Path (Join-Path $ScriptDir "pyproject.toml"))) {
        $SourceRoot = $ScriptDir
    }
    else {
        $TempDir = Join-Path ([System.IO.Path]::GetTempPath()) ("desk-apps-" + [System.Guid]::NewGuid().ToString("N"))
        New-Item -ItemType Directory -Path $TempDir -Force | Out-Null
        Write-Host "Fetching desk-apps repository..."
        if (Get-Command git -ErrorAction SilentlyContinue) {
            $CloneDest = Join-Path $TempDir "desk-apps"
            git clone --depth 1 "$RepoUrl.git" $CloneDest
            $SourceRoot = $CloneDest
        }
        else {
            $ZipPath = Join-Path $TempDir "desk-apps.zip"
            Invoke-WebRequest -Uri "$RepoUrl/archive/refs/heads/main.zip" -OutFile $ZipPath
            Expand-Archive -Path $ZipPath -DestinationPath $TempDir -Force
            $SourceRoot = (Get-ChildItem -Path $TempDir -Directory | Select-Object -First 1).FullName
        }
    }

    Write-Host "[2/5] Installing desk-app CLI via uv..."
    if ($Local) {
        uv tool install --force $SourceRoot
    }
    else {
        uv tool install --force "git+$RepoUrl.git"
    }
    Refresh-UserPath

    Write-Host "[3/5] Installing desk-runtime binary..."
    $BinDir = Join-Path $DeskAppsHome "bin"
    New-Item -ItemType Directory -Path $BinDir -Force | Out-Null
    $RuntimeDest = Join-Path $BinDir "desk-runtime.exe"
    $AssetName = "desk-runtime-windows-x86_64.exe"
    $LocalReleaseBin = Join-Path $SourceRoot "runtime\target\release\desk-runtime.exe"

    if ($Local -and (Test-Path $LocalReleaseBin)) {
        Copy-Item -Path $LocalReleaseBin -Destination $RuntimeDest -Force
        Write-Host "Installed local desk-runtime build to $RuntimeDest"
    }
    else {
        $ReleaseUrl = "$RepoUrl/releases/latest/download/$AssetName"
        try {
            Invoke-WebRequest -Uri $ReleaseUrl -OutFile "$RuntimeDest.tmp"
            Move-Item -Path "$RuntimeDest.tmp" -Destination $RuntimeDest -Force
            Write-Host "Downloaded $AssetName -> $RuntimeDest"
        }
        catch {
            if (Test-Path "$RuntimeDest.tmp") { Remove-Item "$RuntimeDest.tmp" -Force }
            Write-Warning "Prebuilt release asset '$AssetName' is not published yet at $ReleaseUrl."
            Write-Warning "Fallback: build from source with Rust/Cargo: cargo build --release --manifest-path runtime\Cargo.toml"
        }
    }

    Write-Host "[4/5] Installing Antigravity skill (install-as-app)..."
    $GlobalSkillDir = Join-Path $env:USERPROFILE ".gemini\config\skills\install-as-app"
    New-Item -ItemType Directory -Path (Split-Path $GlobalSkillDir -Parent) -Force | Out-Null
    if (Test-Path $GlobalSkillDir) { Remove-Item -Path $GlobalSkillDir -Recurse -Force }
    Copy-Item -Path (Join-Path $SourceRoot "skills\install-as-app") -Destination $GlobalSkillDir -Recurse -Force
    Write-Host "Skill installed -> $GlobalSkillDir"

    if ($ProjectDir) {
        $ProjectSkillDir = Join-Path $ProjectDir ".agent\skills\install-as-app"
        New-Item -ItemType Directory -Path (Split-Path $ProjectSkillDir -Parent) -Force | Out-Null
        if (Test-Path $ProjectSkillDir) { Remove-Item -Path $ProjectSkillDir -Recurse -Force }
        Copy-Item -Path (Join-Path $SourceRoot "skills\install-as-app") -Destination $ProjectSkillDir -Recurse -Force
        Write-Host "Project skill installed -> $ProjectSkillDir"
    }

    Write-Host "[5/5] Installing built-in App Shelf..."
    $ShelfDir = Join-Path $SourceRoot "shelf-app"
    & desk-app install $ShelfDir --approve

    Write-Host ""
    Write-Host "desk-apps installation complete."
    Write-Host "Next steps:"
    Write-Host "  desk-app doctor"
    Write-Host "  desk-app shelf"
}
finally {
    if ($TempDir -and (Test-Path $TempDir)) {
        Remove-Item -Path $TempDir -Recurse -Force -ErrorAction SilentlyContinue
    }
}
