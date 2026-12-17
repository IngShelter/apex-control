@echo off
setlocal EnableExtensions EnableDelayedExpansion
title AC Driver Setup - LiveDashBridge + server cars
color 0F

rem ===========================================================================
rem  Apex Control one-click driver setup
rem
rem  Installs:
rem    * LiveDashBridge  -> <AC>\apps\python\LiveDashBridge
rem    * server car pack -> <AC>\content\cars\<car_id>
rem  and activates the Python app in Documents\Assetto Corsa\cfg\python.ini.
rem
rem  This file is a template: the pitwall replaces the placeholders when it
rem  serves /downloads/AC-Driver-Setup.cmd.
rem
rem  Drag your assettocorsa folder onto this file to skip auto-detection.
rem ===========================================================================

set "BASE=__PITWALL_BASE__"
set "CAR_PACK=__CAR_PACK_ZIP__"
set "STAGE=%TEMP%\acsetup"
set "ZIP_BRIDGE=%STAGE%\LiveDashBridge.zip"
set "ZIP_CAR=%STAGE%\!CAR_PACK!"

set "HAVE_TAR="
where tar.exe >nul 2>&1 && set "HAVE_TAR=1"

echo.
echo   ==============================================
echo    Apex Control driver setup
echo    - LiveDashBridge telemetry app
echo    - server car pack
echo   ==============================================
echo.

where curl.exe >nul 2>&1
if errorlevel 1 (
  echo  [X] curl.exe not found. Windows 10 1803 or newer is required.
  goto :fail
)

if not "%~1"=="" (
  set "ACDIR=%~1"
  goto :check_ac
)

echo  [1/5] Looking for Assetto Corsa...
set "ACDIR="
call :try "C:\Program Files (x86)\Steam\steamapps\common\assettocorsa"
call :try "C:\Program Files\Steam\steamapps\common\assettocorsa"
if defined ACDIR goto :check_ac

set "STEAM="
for /f "usebackq delims=" %%A in (`powershell -NoProfile -Command "try { (Get-ItemProperty 'HKCU:\Software\Valve\Steam' -ErrorAction Stop).SteamPath } catch { }"`) do set "STEAM=%%A"
if defined STEAM (
  set "STEAM=!STEAM:/=\!"
  call :try "!STEAM!\steamapps\common\assettocorsa"
)
if defined ACDIR goto :check_ac

echo.
echo  Could not find Assetto Corsa automatically.
set /p "ACDIR= Paste your assettocorsa folder path: "
set "ACDIR=!ACDIR:"=!"
if not defined ACDIR goto :fail

:check_ac
if not exist "!ACDIR!\acs.exe" (
  echo.
  echo  [X] "!ACDIR!" does not look like an Assetto Corsa folder ^(acs.exe missing^).
  goto :fail
)
echo        Found: "!ACDIR!"

tasklist /fi "imagename eq acs.exe" 2>nul | findstr /I /C:"acs.exe" >nul
if not errorlevel 1 (
  echo.
  echo  [X] Assetto Corsa is running. Close the game completely and run this again.
  goto :fail
)

rem Writing into "Program Files" needs elevation; otherwise the copy fails later.
set "PROBE=!ACDIR!\.acsetup_probe"
break > "!PROBE!" 2>nul
if exist "!PROBE!" (
  del /q "!PROBE!" >nul 2>&1
) else (
  echo.
  echo        Administrator rights are required to write into the game folder.
  echo        Restarting with elevation...
  powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs -ArgumentList '\"!ACDIR!\"'"
  exit /b 0
)

echo.
echo  [2/5] Checking the pitwall at %BASE% ...
curl.exe -s -f -m 15 -o NUL "%BASE%/LiveDashBridge.zip"
if errorlevel 1 (
  echo  [X] Cannot reach the pitwall.
  echo      Connect to the server network/VPN and make sure the server is online.
  goto :fail
)
echo        OK

echo.
echo  [3/5] Downloading LiveDashBridge...
if not exist "%STAGE%" mkdir "%STAGE%" >nul 2>&1
curl.exe -s -f -L -m 120 -o "%ZIP_BRIDGE%" "%BASE%/LiveDashBridge.zip"
if errorlevel 1 (
  echo  [X] Download failed.
  goto :fail
)
echo        OK

echo.
echo  [4/5] Installing the app into apps\python ...
if not exist "!ACDIR!\apps\python" mkdir "!ACDIR!\apps\python" >nul 2>&1
if exist "%STAGE%\unpack" rmdir /s /q "%STAGE%\unpack"
mkdir "%STAGE%\unpack" >nul 2>&1
call :unzip "%ZIP_BRIDGE%" "%STAGE%\unpack"
if errorlevel 1 (
  echo  [X] Could not unpack the app archive.
  goto :fail
)
robocopy "%STAGE%\unpack\apps\python\LiveDashBridge" "!ACDIR!\apps\python\LiveDashBridge" /E /NFL /NDL /NJH /NJS /NP /R:1 /W:1 >nul
if errorlevel 8 (
  echo  [X] Could not copy the app into the game folder.
  goto :fail
)
for /f "tokens=2 delims=/" %%H in ("!BASE!") do set "BRIDGE_HOSTPORT=%%H"
for /f "tokens=1 delims=:" %%A in ("!BRIDGE_HOSTPORT!") do set "BRIDGE_HOST=%%A"
if defined BRIDGE_HOST (
  if not exist "!ACDIR!\apps\python\LiveDashBridge\config.local.ini" (
    >"!ACDIR!\apps\python\LiveDashBridge\config.local.ini" echo [bridge]
    >>"!ACDIR!\apps\python\LiveDashBridge\config.local.ini" echo server_host = !BRIDGE_HOST!
  )
)
echo        OK

echo.
echo  [5/5] Installing the server car pack...
curl.exe -s -f -L -m 180 -o "%ZIP_CAR%" "%BASE%/cars/%CAR_PACK%"
if errorlevel 1 (
  echo  [!] Car pack download failed - the app is still installed.
  goto :python_ini
)
if not exist "!ACDIR!\content\cars" mkdir "!ACDIR!\content\cars" >nul 2>&1
call :unzip "%ZIP_CAR%" "!ACDIR!\content\cars"
if errorlevel 1 (
  echo  [!] Could not unpack the car pack - the app is still installed.
  goto :python_ini
)
echo        OK

:python_ini
echo.
echo        Activating the Python app...
set "PY=%USERPROFILE%\Documents\Assetto Corsa\cfg\python.ini"
if not exist "%PY%" (
  echo        python.ini not found - enable "LiveDashBridge" in AC once instead.
  goto :done
)
findstr /I /L /C:"[LIVEDASHBRIDGE]" "%PY%" >nul
if errorlevel 1 (
  >>"%PY%" echo.
  >>"%PY%" echo [LIVEDASHBRIDGE]
  >>"%PY%" echo ACTIVE=1
  echo        Added [LIVEDASHBRIDGE] ACTIVE=1
) else (
  echo        Already present
)

:done
rmdir /s /q "%STAGE%" >nul 2>&1
echo.
echo   ==============================================
echo    Done. Start Assetto Corsa and join the server.
echo    The LiveDashBridge window should appear in game.
echo   ==============================================
echo.
pause
exit /b 0

:try
if defined ACDIR exit /b 0
if exist "%~1\acs.exe" set "ACDIR=%~1"
exit /b 0

:unzip
if defined HAVE_TAR (
  tar.exe -xf "%~1" -C "%~2"
  exit /b %errorlevel%
)
powershell -NoProfile -Command "Expand-Archive -LiteralPath '%~1' -DestinationPath '%~2' -Force"
exit /b %errorlevel%

:fail
echo.
echo   Setup stopped or incomplete. Check the message above.
echo.
pause
exit /b 1
