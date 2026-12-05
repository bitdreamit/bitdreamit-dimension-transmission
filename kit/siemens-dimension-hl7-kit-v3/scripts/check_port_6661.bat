@echo off
REM ---------------------------------------------------------------------------
REM check_port_6661.bat - WHO owns the DimensionEXL HL7 port on THIS machine?
REM Companion of docs/TROUBLESHOOT-port-6661-BindException.md
REM Run as Administrator on the MIRTH SERVER (Windows).
REM Optional argument: a different port, e.g.  check_port_6661.bat 3608
REM ---------------------------------------------------------------------------

setlocal
set "PORT=6661"
if not "%~1"=="" set "PORT=%~1"

echo === LISTENING sockets on TCP %PORT% ===
netstat -ano | findstr ":%PORT%" | findstr /C:"LISTENING"

echo.
echo === Owner processes ===
for /f "tokens=5" %%P in ('netstat -ano ^| findstr ":%PORT%" ^| findstr /C:"LISTENING"') do tasklist /FI "PID eq %%P"

echo.
echo How to read it:
echo   java.exe    = Mirth holds the port - a channel inside Mirth owns it.
echo                 Undeploy+delete the OLD/duplicate DimensionEXL channel, keep ONE.
echo   python.exe  = dimension_mock_channel.py still running (it defaults to port 6661).
echo                 Stop it - it must never run next to the deployed channel.
echo   other       = another app owns the port - stop it or move the channel port.
endlocal
