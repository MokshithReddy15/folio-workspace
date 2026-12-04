@echo off
setlocal
cd /d "%~dp0"
if exist "%~dp0data\folio-updated.sqlite" if not defined ATLAS_DB (
  echo Note: Folio now uses the unified database data\workspace.sqlite on port 7864.
  echo To open your legacy folio-updated.sqlite instead, set ATLAS_DB to that file before launching.
  echo.
)
set "FOLIO_START_VIEW=settings"
call "%~dp0Open_Folio.cmd"
