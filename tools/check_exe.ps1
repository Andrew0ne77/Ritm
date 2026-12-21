# Проверка собранного EXE: .\tools\check_exe.ps1 [-Exe dist\Ritm.exe] [-ExpectVersion 1.2.3]
# Запускает Ritm.exe --selftest во временной папке данных (настройки пользователя не трогаются)
# и падает, если программа не стартовала, вернула ошибку или версия не совпала.
param(
    [string]$Exe = "dist\Ritm.exe",
    [string]$ExpectVersion = ""
)
$ErrorActionPreference = "Stop"
$exePath = (Resolve-Path $Exe).Path
$work = Join-Path ([IO.Path]::GetTempPath()) ("ritm-selftest-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Force $work | Out-Null
$report = Join-Path $work "report.json"
$oldData = $env:RITM_DATA_DIR
$env:RITM_DATA_DIR = Join-Path $work "data"
try {
    $p = Start-Process -FilePath $exePath -ArgumentList "--selftest", "`"$report`"" -PassThru
    if (-not $p.WaitForExit(120000)) {
        Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue
        throw "Ritm.exe не завершил самопроверку за 120 с"
    }
    if (-not (Test-Path $report)) { throw "Ritm.exe не создал отчёт самопроверки (код выхода $($p.ExitCode))" }
    $r = Get-Content $report -Raw -Encoding utf8 | ConvertFrom-Json
    Write-Host "Версия: $($r.version)"
    $r.checks.PSObject.Properties | ForEach-Object { Write-Host ("  {0,-22} {1}" -f $_.Name, $_.Value) }
    foreach ($e in $r.errors) { Write-Host "ОШИБКА: $e" }
    if ($p.ExitCode -ne 0 -or -not $r.ok) { throw "Самопроверка не пройдена (код выхода $($p.ExitCode))" }
    if ($ExpectVersion -and $r.version -ne $ExpectVersion) {
        throw "Версия в EXE $($r.version), ожидалась $ExpectVersion"
    }
    Write-Host "Самопроверка пройдена"
}
finally {
    $env:RITM_DATA_DIR = $oldData
    # даём onefile-сборке освободить временные файлы, затем убираем папку
    Start-Sleep -Seconds 2
    Remove-Item -Recurse -Force $work -ErrorAction SilentlyContinue
}
