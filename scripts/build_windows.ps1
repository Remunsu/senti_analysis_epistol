param(
    [switch]$SkipInstaller,
    [string]$BasePython = ""
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$BuildVenv = Join-Path $Root ".build-venv"
$Python = Join-Path $BuildVenv "Scripts\python.exe"

function Invoke-Checked {
    param(
        [string]$FilePath,
        [string[]]$CommandArguments
    )

    & $FilePath @CommandArguments
    if ($LASTEXITCODE -ne 0) {
        throw "Команда завершилась с кодом ${LASTEXITCODE}: $FilePath $CommandArguments"
    }
}

if ($env:OS -ne "Windows_NT") {
    throw "Windows-сборку необходимо выполнять в Windows."
}

if (-not (Test-Path $Python)) {
    Write-Host "Создание окружения сборки на Python 3.12..."
    if ($BasePython) {
        Invoke-Checked $BasePython @("-m", "venv", $BuildVenv)
    }
    else {
        Invoke-Checked "py" @("-3.12", "-m", "venv", $BuildVenv)
    }
}

Invoke-Checked $Python @("-c", "import sys; assert sys.version_info[:2] == (3, 12), 'Для сборки требуется Python 3.12'")
Invoke-Checked $Python @("-m", "pip", "install", "--upgrade", "pip")

Write-Host "Установка CPU-версии PyTorch..."
Invoke-Checked $Python @(
    "-m", "pip", "install", "torch",
    "--index-url", "https://download.pytorch.org/whl/cpu"
)
Invoke-Checked $Python @(
    "-m", "pip", "install",
    "-r", (Join-Path $Root "backend\requirements-windows.txt"),
    "-r", (Join-Path $Root "packaging\windows\requirements-build.txt")
)

Write-Host "Сборка frontend..."
Push-Location (Join-Path $Root "frontend")
try {
    Invoke-Checked "npm.cmd" @("ci")
    Invoke-Checked "npm.cmd" @("run", "build")
}
finally {
    Pop-Location
}

Write-Host "Сборка приложения PyInstaller..."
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

if ($SkipInstaller) {
    Write-Host "Готово: dist\SentimentAnalysis\SentimentAnalysis.exe"
    exit 0
}

$IsccCandidates = @(
    (Get-Command iscc.exe -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source -ErrorAction SilentlyContinue),
    "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
    "$env:ProgramFiles\Inno Setup 6\ISCC.exe"
) | Where-Object { $_ -and (Test-Path $_) }

$Iscc = $IsccCandidates | Select-Object -First 1
if (-not $Iscc) {
    throw "Inno Setup 6 не найден. Установите его или запустите сборку с -SkipInstaller."
}

Write-Host "Создание установщика..."
Invoke-Checked $Iscc @((Join-Path $Root "packaging\windows\SentimentAnalysis.iss"))
Write-Host "Готово: installer-dist\SentimentAnalysisSetup.exe"
