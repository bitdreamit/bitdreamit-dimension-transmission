@echo off
setlocal EnableExtensions
title Dimension EXL lis_cache demo seed v4 loader
echo Dimension EXL lis_cache demo seed loader - bundle v1.0 (2026-12-02)
echo.
REM ============================================================================
REM  load_seed.bat - Windows loader for
REM  dimension-exl-lis-cache-seed-v2-mariadb.sql   (v5: seed files keep their v4 names - byte-identical)
REM
REM  Same privilege-aware plan as the ErbaXL v11.1 loader:
REM    - the load runs with --force, so denied CREATE lines are printed and
REM      skipped; the DELETE / INSERT / SELECT steps are what matter;
REM    - probe 1 checks the schema, probes 2-4 verify the seeded rows and
REM      that the demo tube is pending again - they give the real verdict;
REM    - on failure the exact one-time root fix is printed.
REM
REM  SAFETY: the seed deletes ONLY 6d1a0000-marker rows, device_model=
REM  'DimensionEXL' rows and its explicit demo barcode list - the ErbaXL demo
REM  rows (5eed0000 marker) and real production tubes are never touched.
REM
REM  Why this file exists: plain `mariadb` is NOT on PATH on most Windows
REM  installs. This script finds the MariaDB/MySQL command line client for
REM  you - on PATH or in the usual install folders - loads the seed
REM  (idempotent, safe to re-run any time) and prints the verify SELECTs
REM  that are built into the end of the SQL file.
REM
REM  If no client is found: use  python load_seed.py
REM  (pip install pymysql) or open the .sql in HeidiSQL / MySQL Workbench.
REM ============================================================================

set "SQLFILE=%~dp0dimension-exl-lis-cache-seed-v2-mariadb.sql"
if not exist "%SQLFILE%" (
  echo [!] SQL file not found next to this .bat:
  echo     %SQLFILE%
  pause
  exit /b 2
)

set "CLIENT="

REM 1) already on PATH?
where mariadb.exe >nul 2>nul && set "CLIENT=mariadb.exe"
if not defined CLIENT where mysql.exe >nul 2>nul && set "CLIENT=mysql.exe"

REM 2) usual install folders (MariaDB MSI, XAMPP, WAMP)
if not defined CLIENT call :findclient

if not defined CLIENT (
  echo.
  echo [!] No mariadb.exe / mysql.exe found on PATH or in the usual folders.
  echo     Pick one of:
  echo       1. python load_seed.py    ^(needs: pip install pymysql^)
  echo       2. open dimension-exl-lis-cache-seed-v2-mariadb.sql in HeidiSQL /
  echo          MySQL Workbench / phpMyAdmin and run it
  echo       3. add MariaDB's bin folder to PATH, e.g.
  echo          set PATH=%%PATH%%;D:\wamp\bin\mariadb\mariadb11.8.6\bin
  echo.
  pause
  exit /b 2
)

echo Using SQL client: %CLIENT%
echo SQL file       : %SQLFILE%
echo.
set "DBPASS="
set /p DBPASS=Password for MariaDB user 'mirth' (Enter = try empty):
echo.

REM ---- probe 1: does lis_cache exist with all 3 tables? ----------------------
call :probe TABS "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema='lis_cache' AND table_name IN ('lis_worklists','lis_results','lis_sync_state')"
if not defined TABS goto :err_no_schema
if "%TABS%"=="0" goto :err_no_schema
if not "%TABS%"=="3" goto :err_schema_partial
echo [schema] lis_cache is present with all 3 tables.
echo          The seed may print 'Access denied' lines for its CREATE steps -
echo          that is EXPECTED and harmless: only DELETE/INSERT/SELECT count.
echo.

echo --- loading seed (idempotent - safe to re-run any time) --------------------
if "%DBPASS%"=="" (
  "%CLIENT%" --user=mirth --force --default-character-set=utf8mb4 < "%SQLFILE%"
) else (
  "%CLIENT%" --user=mirth --password=%DBPASS% --force --default-character-set=utf8mb4 < "%SQLFILE%"
)
echo.

REM ---- probes 2-4: seeded rows back and demo tube pending again? -------------
call :probe WLC "SELECT COUNT(*) FROM lis_cache.lis_worklists WHERE LEFT(CAST(id AS CHAR),8)='6d1a0000'"
call :probe RSC "SELECT COUNT(*) FROM lis_cache.lis_results WHERE LEFT(CAST(id AS CHAR),8)='6d1a0000'"
call :probe ST "SELECT status FROM lis_cache.lis_worklists WHERE barcode='26121910' LIMIT 1"
if not defined ST set "ST=missing"
echo [probe] seeded rows - lis_worklists: %WLC%  lis_results: %RSC%  tube 26121910 status: %ST%
echo         expected: 27 / 2 / pending
echo.
if "%WLC%"=="27" if "%RSC%"=="2" if "%ST%"=="pending" goto :loaded
goto :err_load

:loaded
echo --- seed loaded. Next steps ------------------------------------------------
echo   python dimension_exl_demo_runner.py selftest
echo   python dimension_exl_demo_runner.py query --barcode 26121910 --expect-order
echo   python dimension_exl_demo_runner.py results --barcode 26121910 --tests GluP=101:mg/dL
echo   python dimension_exl_simulator.py --scenario all
echo.
pause
exit /b 0

:err_no_schema
echo.
echo [!] Cannot read the lis_cache schema - wrong password, server not running,
echo     or the database does not exist yet. If you saw ERROR 1045 above, the
echo     password was wrong; otherwise run this ONE-TIME root fix in cmd.exe
echo     (then re-run this .bat):
echo.
echo   "D:\wamp\bin\mariadb\mariadb11.8.6\bin\mariadb.exe" -u root -p --force -e "CREATE DATABASE IF NOT EXISTS lis_cache CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci; GRANT ALL PRIVILEGES ON lis_cache.* TO 'mirth'@'localhost'; GRANT ALL PRIVILEGES ON lis_cache.* TO 'mirth'@'127.0.0.1'; GRANT ALL PRIVILEGES ON lis_cache.* TO 'mirth'@'%%'; FLUSH PRIVILEGES;"
echo.
echo     (press Enter at the password prompt if root has no password; adjust
echo      the client path if your MariaDB lives elsewhere)
echo     Alternative: python load_seed.py
pause
exit /b 2

:err_schema_partial
echo.
echo [!] The lis_cache schema is INCOMPLETE: only %TABS% of 3 tables found.
echo     Run the one-time root fix printed by:  python load_seed.py
pause
exit /b 2

:err_load
echo.
echo [!] Load FAILED - expected 27/2 seeded marker rows with tube 26121910
echo     pending, got rows: %WLC% / %RSC% and tube status: %ST%.
echo     If you saw ERROR 1045 above, the password was wrong. If you saw
echo     ERROR 1044/1142 on the DELETE or INSERT steps, the 'mirth' user lacks
echo     DML rights - run this ONE-TIME root fix in cmd.exe:
echo.
echo   "D:\wamp\bin\mariadb\mariadb11.8.6\bin\mariadb.exe" -u root -p --force -e "GRANT ALL PRIVILEGES ON lis_cache.* TO 'mirth'@'localhost'; GRANT ALL PRIVILEGES ON lis_cache.* TO 'mirth'@'127.0.0.1'; GRANT ALL PRIVILEGES ON lis_cache.* TO 'mirth'@'%%'; FLUSH PRIVILEGES;"
echo.
echo     Alternative: python load_seed.py
pause
exit /b 1

:probe
REM  %1 = variable name, %2 = one-line SQL without double quotes and without %
> "%TEMP%\dim_probe.sql" echo %~2
if "%DBPASS%"=="" (
  "%CLIENT%" --user=mirth --batch --skip-column-names < "%TEMP%\dim_probe.sql" > "%TEMP%\dim_probe.out" 2>nul
) else (
  "%CLIENT%" --user=mirth --password=%DBPASS% --batch --skip-column-names < "%TEMP%\dim_probe.sql" > "%TEMP%\dim_probe.out" 2>nul
)
set "%~1="
if exist "%TEMP%\dim_probe.out" for /f "usebackq delims=" %%A in ("%TEMP%\dim_probe.out") do if not defined %~1 set "%~1=%%A"
del "%TEMP%\dim_probe.sql" "%TEMP%\dim_probe.out" 2>nul
goto :eof

:findclient
REM  1) this machine: WAMP MariaDB (hard-coded current version)
if not defined CLIENT if exist "D:\wamp\bin\mariadb\mariadb11.8.6\bin\mariadb.exe" set "CLIENT=D:\wamp\bin\mariadb\mariadb11.8.6\bin\mariadb.exe"
if not defined CLIENT if exist "D:\wamp\bin\mariadb\mariadb11.8.6\bin\mysql.exe"   set "CLIENT=D:\wamp\bin\mariadb\mariadb11.8.6\bin\mysql.exe"

REM  2) this machine: any future WAMP MariaDB version under D:\wamp\bin\mariadb
if not defined CLIENT for /d %%D in ("D:\wamp\bin\mariadb\*") do (
  if not defined CLIENT if exist "%%D\bin\mariadb.exe" set "CLIENT=%%D\bin\mariadb.exe"
  if not defined CLIENT if exist "%%D\bin\mysql.exe"   set "CLIENT=%%D\bin\mysql.exe"
)

REM  3) this machine: WAMP MySQL (older layout)
if not defined CLIENT for /d %%D in ("D:\wamp\bin\mysql\*") do (
  if not defined CLIENT if exist "%%D\bin\mysql.exe"   set "CLIENT=%%D\bin\mysql.exe"
)

REM  4) official MariaDB MSI (any version)
for /d %%D in ("C:\Program Files\MariaDB *") do (
  if not defined CLIENT if exist "%%D\bin\mariadb.exe" set "CLIENT=%%D\bin\mariadb.exe"
  if not defined CLIENT if exist "%%D\bin\mysql.exe"   set "CLIENT=%%D\bin\mysql.exe"
)
for /d %%D in ("C:\Program Files (x86)\MariaDB *") do (
  if not defined CLIENT if exist "%%D\bin\mariadb.exe" set "CLIENT=%%D\bin\mariadb.exe"
  if not defined CLIENT if exist "%%D\bin\mysql.exe"   set "CLIENT=%%D\bin\mysql.exe"
)

REM  5) XAMPP
if not defined CLIENT if exist "C:\xampp\mysql\bin\mariadb.exe" set "CLIENT=C:\xampp\mysql\bin\mariadb.exe"
if not defined CLIENT if exist "C:\xampp\mysql\bin\mysql.exe"   set "CLIENT=C:\xampp\mysql\bin\mysql.exe"

REM  6) WAMP on C:
for /d %%D in ("C:\wamp64\bin\mysql\*") do (
  if not defined CLIENT if exist "%%D\bin\mysql.exe"   set "CLIENT=%%D\bin\mysql.exe"
)
for /d %%D in ("C:\wamp64\bin\mariadb\*") do (
  if not defined CLIENT if exist "%%D\bin\mariadb.exe" set "CLIENT=%%D\bin\mariadb.exe"
)

REM  7) Bitnami
for /d %%D in ("C:\Bitnami\wampstack*\mysql\*") do (
  if not defined CLIENT if exist "%%D\bin\mysql.exe"   set "CLIENT=%%D\bin\mysql.exe"
)
goto :eof
