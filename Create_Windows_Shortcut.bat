@echo off
setlocal
cd /d "%~dp0"

set "APP_DIR=%~dp0"
if "%APP_DIR:~-1%"=="\" set "APP_DIR=%APP_DIR:~0,-1%"

powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$ws = New-Object -ComObject WScript.Shell;" ^
  "$desktop = [Environment]::GetFolderPath('Desktop');" ^
  "$startMenu = Join-Path ([Environment]::GetFolderPath('Programs')) 'Smart Business Insights.lnk';" ^
  "$target = if (Test-Path '%APP_DIR%\SmartBusinessInsights.exe') { '%APP_DIR%\SmartBusinessInsights.exe' } else { '%APP_DIR%\Smart_Business_Insights.vbs' };" ^
  "foreach ($dest in @((Join-Path $desktop 'Smart Business Insights.lnk'), $startMenu)) {" ^
  "  $sc = $ws.CreateShortcut($dest);" ^
  "  $sc.TargetPath = $target;" ^
  "  $sc.WorkingDirectory = '%APP_DIR%';" ^
  "  $sc.IconLocation = '%APP_DIR%\assets\app_icon.ico';" ^
  "  $sc.Description = 'Smart Business Insights - Offline Business Analytics';" ^
  "  $sc.Save();" ^
  "}"
if errorlevel 1 (
    echo Could not create Windows shortcuts.
    pause
    exit /b 1
)
echo Created Desktop and Start Menu shortcuts for Smart Business Insights.
pause
