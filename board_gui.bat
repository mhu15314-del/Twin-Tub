@echo off
setlocal
set "REPO_DIR=%~dp0"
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
if defined PYW (
    start "" "%PYW%" "%REPO_DIR%scripts\gui.py" %*
) else (
    start "" python "%REPO_DIR%scripts\gui.py" %*
)
endlocal
