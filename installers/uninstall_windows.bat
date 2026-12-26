@echo off
setlocal

echo === EthioCaptions Uninstaller (Windows) ===
set "EXT_DEST=%APPDATA%\Adobe\CEP\extensions\EthioCaptions"

if exist "%EXT_DEST%" (
    REM Remove junction/symlink cleanly first without touching target files
    rmdir "%EXT_DEST%" 2>nul
    if exist "%EXT_DEST%" rmdir /S /Q "%EXT_DEST%" 2>nul
    echo Removed extension at %EXT_DEST%
) else (
    echo Extension was not installed at %EXT_DEST%
)

echo Note: Your saved Gemini API key (Windows Credential Manager), downloaded models,
echo       and exported .srt/.json caption files were preserved.
pause
