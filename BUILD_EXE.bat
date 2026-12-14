@echo off
setlocal
cd /d "%~dp0"

set "CSC=C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
if not exist "%CSC%" set "CSC=C:\Windows\Microsoft.NET\Framework\v4.0.30319\csc.exe"

if not exist "%CSC%" (
    echo ERROR: .NET 4.x C# compiler ^(csc.exe^) was not found on this machine.
    exit /b 1
)

"%CSC%" /nologo /target:winexe /optimize+ /win32icon:"assets\app_icon.ico" /reference:System.Windows.Forms.dll /out:"SmartBusinessInsights.exe" "launcher\SmartBusinessInsightsLauncher.cs"
if errorlevel 1 (
    echo Build failed.
    exit /b 1
)

echo Built SmartBusinessInsights.exe successfully.
endlocal
