@echo off
setlocal
set "SCRIPT_DIR=%~dp0"
set "GUI_PY=%SCRIPT_DIR%gui.py"
set "ICO_PATH=%SCRIPT_DIR%blackboard.ico"
set "PYW="
for /f "delims=" %%i in ('where pythonw 2^>nul') do (
    if not defined PYW set "PYW=%%i"
)
if not defined PYW (
    for /f "delims=" %%i in ('where python 2^>nul') do (
        if not defined PYW (
            if exist "%%~dpipythonw.exe" set "PYW=%%~dpipythonw.exe"
        )
    )
)
if not defined PYW (
    echo [ERROR] pythonw.exe not found in PATH.
    pause
    exit /b 1
)
echo Using pythonw: %PYW%
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$q = [char]34; $ws = New-Object -ComObject WScript.Shell; " ^
  "$targets = @([Environment]::GetFolderPath('Desktop'), (Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs')); " ^
  "foreach ($dir in $targets) { " ^
  "  if (Test-Path $dir) { " ^
  "    $lnkPath = Join-Path $dir 'Local Blackboard.lnk'; " ^
  "    $lnk = $ws.CreateShortcut($lnkPath); " ^
  "    $lnk.TargetPath = $env:PYW; " ^
  "    $lnk.Arguments = $q + $env:GUI_PY + $q; " ^
  "    $lnk.WorkingDirectory = $env:SCRIPT_DIR; " ^
  "    if (Test-Path $env:ICO_PATH) { $lnk.IconLocation = $env:ICO_PATH + ',0'; } " ^
  "    $lnk.Description = 'Local Blackboard HUD'; " ^
  "    $lnk.Save(); " ^
  "    Write-Host ('Created: ' + $lnkPath); " ^
  "  } " ^
  "}"
echo.
echo Done! Launch 'Local Blackboard' from Desktop or Start Menu,
echo and right-click its taskbar icon while running to Pin to Taskbar.
pause
endlocal
