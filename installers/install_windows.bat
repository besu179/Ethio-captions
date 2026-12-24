@echo off
setlocal EnableDelayedExpansion

echo === EthioCaptions Installer (Windows) ===
set "SCRIPT_DIR=%~dp0"
set "EXT_DEST=%APPDATA%\Adobe\CEP\extensions\EthioCaptions"
set "FONTS_DEST=%LOCALAPPDATA%\Microsoft\Windows\Fonts"
set "STYLES_DEST=%USERPROFILE%\Documents\Adobe\Common\Assets\Text Styles"

REM 1. Enable unsigned CEP extensions for Premiere Pro 2022-2026+ (CSXS 11, 12, 13)
echo [1/4] Enabling Adobe CEP PlayerDebugMode (CSXS 11, 12, 13)...
reg add "HKCU\Software\Adobe\CSXS.11" /v PlayerDebugMode /t REG_SZ /d 1 /f >nul
reg add "HKCU\Software\Adobe\CSXS.12" /v PlayerDebugMode /t REG_SZ /d 1 /f >nul
reg add "HKCU\Software\Adobe\CSXS.13" /v PlayerDebugMode /t REG_SZ /d 1 /f >nul

REM 2. Install bundled fonts (per-user, no Administrator prompt required)
echo [2/4] Installing bundled Ethiopic/Qubee fonts (if present)...
set "FONTS_SRC=%SCRIPT_DIR%assets\fonts"
if not exist "%FONTS_SRC%" set "FONTS_SRC=%SCRIPT_DIR%..\assets\fonts"
if exist "%FONTS_SRC%" (
    if not exist "%FONTS_DEST%" mkdir "%FONTS_DEST%"
    for %%F in ("%FONTS_SRC%\*.ttf" "%FONTS_SRC%\*.otf") do (
        if exist "%%~fF" (
            copy /Y "%%~fF" "%FONTS_DEST%\%%~nxF" >nul
            reg add "HKCU\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts" /v "%%~nF (TrueType)" /t REG_SZ /d "%FONTS_DEST%\%%~nxF" /f >nul
            echo   Installed font: %%~nxF
        )
    )
)

REM 3. Install Premiere Pro Text Style (.prtextstyle) preset if present
echo [3/4] Installing Premiere Pro caption text style (if present)...
set "STYLES_SRC=%SCRIPT_DIR%assets\styles"
if not exist "%STYLES_SRC%" set "STYLES_SRC=%SCRIPT_DIR%..\assets\styles"
if exist "%STYLES_SRC%" (
    if not exist "%STYLES_DEST%" mkdir "%STYLES_DEST%"
    for %%S in ("%STYLES_SRC%\*.prtextstyle") do (
        if exist "%%~fS" (
            copy /Y "%%~fS" "%STYLES_DEST%\%%~nxS" >nul
            echo   Installed text style: %%~nxS
        )
    )
)

REM 4. Install CEP extension (copy release bundle or link dev repo with --dev)
echo [4/4] Installing Premiere Pro CEP extension...
if not exist "%APPDATA%\Adobe\CEP\extensions" mkdir "%APPDATA%\Adobe\CEP\extensions"
set "EXT_SRC=%SCRIPT_DIR%premiere-cep"
if not exist "%EXT_SRC%" set "EXT_SRC=%SCRIPT_DIR%..\plugins\premiere-cep"

if exist "%EXT_DEST%" (
    REM Remove junction/symlink cleanly first without touching target files
    rmdir "%EXT_DEST%" 2>nul
    if exist "%EXT_DEST%" rmdir /S /Q "%EXT_DEST%" 2>nul
    if exist "%EXT_DEST%" del /F /Q "%EXT_DEST%" 2>nul
)

if /I "%~1"=="--dev" (
    mklink /J "%EXT_DEST%" "%EXT_SRC%" >nul
    echo   Linked dev extension junction -> %EXT_SRC%
) else (
    xcopy /E /I /Y "%EXT_SRC%" "%EXT_DEST%" >nul
    echo   Copied extension -> %EXT_DEST%
)

echo.
echo Done! Restart Adobe Premiere Pro and open: Window ^> Extensions ^> EthioCaptions
pause
