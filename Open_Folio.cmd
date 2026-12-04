@echo off
setlocal
cd /d "%~dp0"
if not exist app.py (
  echo Extract the entire Folio_Workspace.zip before opening this launcher.
  pause
  exit /b 1
)
set "FOLIO_PY=python"
python -c "import sys; assert sys.version_info >= (3,11)" >nul 2>&1
if errorlevel 1 set "FOLIO_PY=py -3"
%FOLIO_PY% -c "import sys; assert sys.version_info >= (3,11)" >nul 2>&1
if errorlevel 1 (
  echo Install Python 3.11 or newer, then open this launcher again.
  pause
  exit /b 1
)
%FOLIO_PY% -c "import importlib.metadata as m, re, flask, PIL, PyPDF2, pypdfium2, numpy; v=lambda p: tuple(int(x) for x in re.match(r'(\d+(?:\.\d+)*)', m.version(p)).group(1).split('.')); assert (3,0)<=v('Flask')<(4,) and m.version('PyPDF2')=='3.0.1' and (4,30)<=v('pypdfium2')<(6,) and (10,)<=v('Pillow')<(14,) and (1,26)<=v('numpy')<(3,)" >nul 2>&1
if errorlevel 1 (
  %FOLIO_PY% -m pip install -r requirements.txt
  if errorlevel 1 (
    echo Dependency installation failed. See the error above.
    pause
    exit /b 1
  )
  %FOLIO_PY% -c "import importlib.metadata as m, re, flask, PIL, PyPDF2, pypdfium2, numpy; v=lambda p: tuple(int(x) for x in re.match(r'(\d+(?:\.\d+)*)', m.version(p)).group(1).split('.')); assert (3,0)<=v('Flask')<(4,) and m.version('PyPDF2')=='3.0.1' and (4,30)<=v('pypdfium2')<(6,) and (10,)<=v('Pillow')<(14,) and (1,26)<=v('numpy')<(3,)" >nul 2>&1
  if errorlevel 1 (
    echo Installed package versions do not satisfy requirements.txt.
    pause
    exit /b 1
  )
)
%FOLIO_PY% launch_folio.py
if errorlevel 1 pause
