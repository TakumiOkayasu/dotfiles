@echo off
setlocal DisableDelayedExpansion
where.exe pwsh.exe >nul 2>&1
if errorlevel 1 (
    >&2 echo PowerShell 7 ^(pwsh.exe^) is required on PATH.
    exit /b 1
)
pwsh.exe -NoLogo -NoProfile -File "%~dp0installer.ps1" %*
exit /b %ERRORLEVEL%
