# Сборка Ritm.exe: .\build.ps1                (результат — dist\Ritm.exe, версия из ritm\__init__.py)
#                  .\build.ps1 -Version 1.2.3  (версия релиза; так собирает GitHub Actions по тегу v1.2.3)
param(
    [string]$Version = ""
)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

# Windows PowerShell не останавливается на ошибках внешних программ — проверяем код выхода сами
function Invoke-Checked([string]$what, [scriptblock]$cmd) {
    & $cmd
    if ($LASTEXITCODE -ne 0) { throw "$what завершилось с кодом $LASTEXITCODE" }
}

if ($Version -and $Version -notmatch '^\d+\.\d+\.\d+$') { throw "Версия должна быть вида 1.2.3, получено: $Version" }

if (-not (Test-Path .venv)) { Invoke-Checked "Создание .venv" { python -m venv .venv } }
$py = ".\.venv\Scripts\python.exe"
Invoke-Checked "Установка зависимостей" { & $py -m pip install -q --disable-pip-version-check -r requirements.txt pyinstaller }
# Python 3.13.0 в venv не находит Tcl/Tk — подсказываем путь к базовой установке
$base = (& $py -c "import sys; print(sys.base_prefix)").Trim()
if (Test-Path "$base\tcl\tcl8.6") { $env:TCL_LIBRARY = "$base\tcl\tcl8.6"; $env:TK_LIBRARY = "$base\tcl\tk8.6" }

$versionFile = "ritm\_version.py"
$infoFile = "build\version_info.txt"
try {
    if ($Version) {
        Set-Content -Path $versionFile -Value "VERSION = `"$Version`"" -Encoding ascii
    }
    $appVersion = (& $py -c "import ritm; print(ritm.VERSION)").Trim()
    if ($appVersion -notmatch '^\d+\.\d+\.\d+$') { throw "Не удалось определить версию программы: $appVersion" }
    Write-Host "Версия: $appVersion"

    Invoke-Checked "Иконка" { & $py tools\make_icon.py }
    Invoke-Checked "Юнит-тесты" { & $py -m unittest tests.test_core }

    # Свойства файла (Проводник → Свойства → Подробно)
    $v = ($appVersion.Split(".") + "0") -join ", "
    New-Item -ItemType Directory -Force build | Out-Null
    @"
VSVersionInfo(
  ffi=FixedFileInfo(filevers=($v), prodvers=($v), mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1,
                    subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('041904B0', [
      StringStruct('FileDescription', 'Ritm - desktop widgets'),
      StringStruct('FileVersion', '$appVersion'),
      StringStruct('ProductName', 'Ritm'),
      StringStruct('ProductVersion', '$appVersion'),
      StringStruct('OriginalFilename', 'Ritm.exe'),
      StringStruct('InternalName', 'Ritm')])]),
    VarFileInfo([VarStruct('Translation', [1049, 1200])])
  ]
)
"@ | Set-Content -Path $infoFile -Encoding utf8

    Invoke-Checked "PyInstaller" {
        & $py -m PyInstaller --noconfirm --clean --onefile --windowed --name Ritm `
            --icon assets\icon.ico --add-data "assets;assets" `
            --hidden-import tzdata --collect-data tzdata `
            --version-file $infoFile `
            --exclude-module unittest --exclude-module pydoc --exclude-module tests `
            --distpath dist --workpath build main.py
    }
}
finally {
    if ($Version) { Remove-Item -Force $versionFile -ErrorAction SilentlyContinue }
    Remove-Item -Recurse -Force build -ErrorAction SilentlyContinue
}
Write-Host "Готово: dist\Ritm.exe ($appVersion)"
