param(
    [switch]$SkipInstaller,
    [string]$BasePython = "",
    [string]$Version = "0.1.0"
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$BuildVenv = Join-Path $Root ".build-venv"
$Python = Join-Path $BuildVenv "Scripts\python.exe"
$SelfCheckData = Join-Path $Root ".self-check-data"
$WebViewBootstrapper = Join-Path $Root "packaging\windows\MicrosoftEdgeWebview2Setup.exe"

function Invoke-Checked {
    param(
        [string]$FilePath,
        [string[]]$CommandArguments
    )

    & $FilePath @CommandArguments
    if ($LASTEXITCODE -ne 0) {
        throw "Command failed with exit code ${LASTEXITCODE}: $FilePath $CommandArguments"
    }
}

if ($env:OS -ne "Windows_NT") {
    throw "The Windows build must run on Windows."
}

if ($Version -notmatch '^\d+\.\d+\.\d+(\.\d+)?$') {
    throw "Version must contain three or four numeric components."
}

if (-not (Test-Path $Python)) {
    Write-Host "Creating the Python 3.12 build environment..."
    if ($BasePython) {
        Invoke-Checked $BasePython @("-m", "venv", $BuildVenv)
    }
    else {
        Invoke-Checked "py" @("-3.12", "-m", "venv", $BuildVenv)
    }
}

Invoke-Checked $Python @("-c", "import sys; assert sys.version_info[:2] == (3, 12), 'Python 3.12 is required for the build'")
Invoke-Checked $Python @("-m", "pip", "install", "--upgrade", "pip")

Write-Host "Installing the CPU version of PyTorch..."
Invoke-Checked $Python @(
    "-m", "pip", "install", "torch==2.11.0",
    "--index-url", "https://download.pytorch.org/whl/cpu"
)
Invoke-Checked $Python @(
    "-m", "pip", "install",
    "-r", (Join-Path $Root "backend\requirements-windows.txt"),
    "-r", (Join-Path $Root "packaging\windows\requirements-build.txt")
)

Write-Host "Running backend and launcher tests..."
Push-Location $Root
try {
    Invoke-Checked $Python @("backend\manage.py", "test", "corpora")
    Invoke-Checked $Python @("-m", "unittest", "discover", "-s", "tests")
}
finally {
    Pop-Location
}

Write-Host "Building the frontend..."
Push-Location (Join-Path $Root "frontend")
try {
    Invoke-Checked "npm.cmd" @("ci")
    Invoke-Checked "npm.cmd" @("run", "build")
}
finally {
    Pop-Location
}

Write-Host "Building the application with PyInstaller..."
Push-Location $Root
try {
    Invoke-Checked $Python @(
        "-m", "PyInstaller", "--noconfirm", "--clean",
        "packaging\windows\SentimentAnalysis.spec"
    )
}
finally {
    Pop-Location
}

Write-Host "Running the packaged application self-check..."
$PreviousAppDataDir = $env:APP_DATA_DIR
$env:APP_DATA_DIR = $SelfCheckData
$SelfCheckPassed = $false
try {
    Invoke-Checked (Join-Path $Root "dist\SentimentAnalysis\SentimentAnalysis.exe") @("--self-check")
    $SelfCheckPassed = $true
}
finally {
    if ($PreviousAppDataDir) {
        $env:APP_DATA_DIR = $PreviousAppDataDir
    }
    else {
        Remove-Item Env:APP_DATA_DIR -ErrorAction SilentlyContinue
    }
    if ($SelfCheckPassed) {
        Remove-Item $SelfCheckData -Recurse -Force -ErrorAction SilentlyContinue
    }
    else {
        Write-Warning "Packaged application diagnostics were preserved in $SelfCheckData"
    }
}

if ($SkipInstaller) {
    Write-Host "Done: dist\SentimentAnalysis\SentimentAnalysis.exe"
    exit 0
}

Write-Host "Downloading the Microsoft WebView2 bootstrapper..."
Invoke-WebRequest `
    -Uri "https://go.microsoft.com/fwlink/p/?LinkId=2124703" `
    -OutFile $WebViewBootstrapper
$WebViewSignature = Get-AuthenticodeSignature $WebViewBootstrapper
if ($WebViewSignature.Status -ne "Valid") {
    throw "The downloaded WebView2 bootstrapper has an invalid signature."
}

$IsccCandidates = @(
    (Get-Command iscc.exe -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source -ErrorAction SilentlyContinue),
    "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
    "$env:ProgramFiles\Inno Setup 6\ISCC.exe"
) | Where-Object { $_ -and (Test-Path $_) }

$Iscc = $IsccCandidates | Select-Object -First 1
if (-not $Iscc) {
    throw "Inno Setup 6 was not found. Install it or use -SkipInstaller."
}

Write-Host "Creating the installer..."
Invoke-Checked $Iscc @(
    "/DMyAppVersion=$Version",
    (Join-Path $Root "packaging\windows\SentimentAnalysis.iss")
)

$Installer = Get-ChildItem `
    (Join-Path $Root "installer-dist\SentimentAnalysisSetup-*.exe") |
    Sort-Object LastWriteTime -Descending |
    Select-Object -First 1

if (-not $Installer) {
    throw "The generated installer was not found."
}

$InstallerHash = Get-FileHash $Installer.FullName -Algorithm SHA256
"$($InstallerHash.Hash.ToLower()) *$($Installer.Name)" |
    Set-Content "$($Installer.FullName).sha256" -Encoding ascii
Write-Host "Done: $($Installer.FullName)"
