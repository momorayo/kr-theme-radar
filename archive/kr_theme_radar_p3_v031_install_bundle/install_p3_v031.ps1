# KR Theme Radar P3 v0.3 safe overlay installer
$ErrorActionPreference = "Stop"
$ProjectRoot = "F:\정리 폴더\개발\kr-theme-radar"
$ZipName = "kr_theme_radar_p3_v0.3.1_patch.zip"

Write-Host ""
Write-Host "KR Theme Radar - P3 v0.3 안전 설치" -ForegroundColor Cyan
Write-Host "대상: $ProjectRoot"
Write-Host ""

if (-not (Test-Path -LiteralPath $ProjectRoot -PathType Container)) {
    throw "프로젝트 폴더를 찾을 수 없습니다: $ProjectRoot"
}

$downloads = Join-Path $env:USERPROFILE "Downloads"
$zipCandidates = @()
if (Test-Path -LiteralPath $downloads) {
    $zipCandidates += Get-ChildItem -LiteralPath $downloads -Filter $ZipName -File -ErrorAction SilentlyContinue
}
$zipCandidates += Get-ChildItem -LiteralPath $ProjectRoot -Filter $ZipName -File -ErrorAction SilentlyContinue
$archiveFolder = Join-Path $ProjectRoot "archive"
if (Test-Path -LiteralPath $archiveFolder) {
    $zipCandidates += Get-ChildItem -LiteralPath $archiveFolder -Filter $ZipName -File -ErrorAction SilentlyContinue
}

if ($zipCandidates.Count -eq 0) {
    $manual = Read-Host "패치 ZIP의 전체 경로를 입력하세요"
    if (-not (Test-Path -LiteralPath $manual -PathType Leaf)) { throw "ZIP 파일을 찾을 수 없습니다." }
    $ZipPath = (Resolve-Path -LiteralPath $manual).Path
} else {
    $ZipPath = $zipCandidates | Sort-Object LastWriteTime -Descending | Select-Object -First 1 -ExpandProperty FullName
}
Write-Host "패치 ZIP: $ZipPath"

# Validate archive contents before touching the project.
Add-Type -AssemblyName System.IO.Compression.FileSystem
$archive = [System.IO.Compression.ZipFile]::OpenRead($ZipPath)
try {
    $required = @(
        "project3/scripts/server.py",
        "project3/scripts/analyzer.py",
        "project3/scripts/theme_dictionary.py",
        "project3/tests/test_core.py",
        "data/project3/theme_keyword_dictionary.json"
    )
    $names = @($archive.Entries | ForEach-Object { $_.FullName.Replace("\","/") })
    foreach ($item in $required) {
        if ($names -notcontains $item) { throw "패치 ZIP 구성 오류: $item 파일이 없습니다." }
    }
} finally {
    $archive.Dispose()
}

# Refuse to overlay while the production P3 port is listening.
$listener = Get-NetTCPConnection -LocalPort 8767 -State Listen -ErrorAction SilentlyContinue
if ($listener) {
    throw "8767 포트(P3 서버)가 사용 중입니다. P3 서버를 종료한 뒤 설치 스크립트를 다시 실행하세요."
}

$stamp = Get-Date -Format "yyyyMMdd_HHmmss"
$backupRoot = Join-Path $ProjectRoot "backup\p3_v031_$stamp"
$tempRoot = Join-Path $env:TEMP "kr_theme_radar_p3_v031_$stamp"
New-Item -ItemType Directory -Path $backupRoot -Force | Out-Null
New-Item -ItemType Directory -Path $tempRoot -Force | Out-Null

try {
    [System.IO.Compression.ZipFile]::ExtractToDirectory($ZipPath, $tempRoot)

    $relativeFiles = @(
        "project3/scripts/server.py",
        "project3/scripts/analyzer.py",
        "project3/scripts/theme_dictionary.py",
        "project3/tests/test_core.py",
        "data/project3/theme_keyword_dictionary.json"
    )

    foreach ($rel in $relativeFiles) {
        $dest = Join-Path $ProjectRoot $rel
        if (Test-Path -LiteralPath $dest -PathType Leaf) {
            $backup = Join-Path $backupRoot $rel
            $backupDir = Split-Path -Parent $backup
            New-Item -ItemType Directory -Path $backupDir -Force | Out-Null
            Copy-Item -LiteralPath $dest -Destination $backup
        }
    }

    foreach ($rel in $relativeFiles) {
        $src = Join-Path $tempRoot $rel
        $dest = Join-Path $ProjectRoot $rel
        $destDir = Split-Path -Parent $dest
        New-Item -ItemType Directory -Path $destDir -Force | Out-Null
        Copy-Item -LiteralPath $src -Destination $dest -Force
    }

    # Run the focused P3 unit tests using the available Python interpreter.
    $project3 = Join-Path $ProjectRoot "project3"
    $pythonCandidates = @(
        (Join-Path $ProjectRoot ".venv\Scripts\python.exe"),
        (Join-Path $ProjectRoot "venv\Scripts\python.exe")
    )
    $pythonExe = $pythonCandidates | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
    if (-not $pythonExe) {
        $cmd = Get-Command python -ErrorAction SilentlyContinue
        if ($cmd) { $pythonExe = $cmd.Source }
    }
    if (-not $pythonExe) { throw "Python 실행 파일을 찾지 못했습니다." }

    Push-Location $project3
    try {
        & $pythonExe -m unittest discover -s tests -v
        if ($LASTEXITCODE -ne 0) { throw "P3 단위 테스트 실패 (exit=$LASTEXITCODE)" }
        & $pythonExe -m py_compile scripts/server.py scripts/analyzer.py scripts/providers.py scripts/theme_dictionary.py tests/test_core.py
        if ($LASTEXITCODE -ne 0) { throw "Python 문법 검사 실패 (exit=$LASTEXITCODE)" }
    } finally {
        Pop-Location
    }

    Write-Host ""
    Write-Host "설치 및 검증 완료!" -ForegroundColor Green
    Write-Host "백업 위치: $backupRoot"
    Write-Host "DB, .env, API 키, 캐시 파일은 변경하지 않았습니다."
} catch {
    Write-Host "오류 발생: $($_.Exception.Message)" -ForegroundColor Red
    Write-Host "기존 파일 복원을 시도합니다..." -ForegroundColor Yellow
    foreach ($rel in @(
        "project3/scripts/server.py",
        "project3/scripts/analyzer.py",
        "project3/scripts/theme_dictionary.py",
        "project3/tests/test_core.py",
        "data/project3/theme_keyword_dictionary.json"
    )) {
        $backup = Join-Path $backupRoot $rel
        $dest = Join-Path $ProjectRoot $rel
        if (Test-Path -LiteralPath $backup -PathType Leaf) {
            Copy-Item -LiteralPath $backup -Destination $dest -Force
        } elseif ($rel -eq "project3/scripts/theme_dictionary.py" -or $rel -eq "data/project3/theme_keyword_dictionary.json") {
            if (Test-Path -LiteralPath $dest -PathType Leaf) { Remove-Item -LiteralPath $dest -Force }
        }
    }
    throw "설치가 중단되었습니다. 백업: $backupRoot"
} finally {
    if (Test-Path -LiteralPath $tempRoot) { Remove-Item -LiteralPath $tempRoot -Recurse -Force }
}
