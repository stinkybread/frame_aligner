@echo off
rem Starts FrameAligner. The first time, it sets up a private Python in the "runtime" folder.
rem Written without ( ) blocks on purpose: folder names such as "FrameAligner (1)" break those.
setlocal DisableDelayedExpansion
title FrameAligner
cd /d "%~dp0"

if not exist "app\app.py" goto not_extracted
if not exist "tools\uv.exe" goto not_extracted

rem Keep everything inside this folder, and leave any Python already on this PC alone
set "UV_PYTHON_INSTALL_DIR=%~dp0runtime\python"
set "UV_CACHE_DIR=%~dp0runtime\cache"
set "UV_PYTHON_PREFERENCE=only-managed"
set "UV_PYTHON_INSTALL_BIN=0"
set "UV_PYTHON_INSTALL_REGISTRY=0"
set "UV_NO_CONFIG=1"
set "TORCH_HOME=%~dp0runtime\torch"
set "PYTHONHOME="
set "PYTHONPATH="
set "PYTHONNOUSERSITE=1"
set "PYTHONUTF8=1"

call :find_python
if not defined PY goto setup
if not exist "runtime\installed.lock" goto setup
rem A newer FrameAligner copied over this one may need other versions
"%PY%" -c "import filecmp, sys; sys.exit(not filecmp.cmp('app/requirements.lock', 'runtime/installed.lock', False))"
if %ERRORLEVEL% neq 0 goto setup
if defined FRAMEALIGNER_ADD_GPU goto gpu
goto start

:setup
set "NVIDIA="
if exist "%SystemRoot%\System32\nvidia-smi.exe" set "NVIDIA=1"
if exist "runtime\gpu.txt" set "FRAMEALIGNER_ADD_GPU=1"
echo.
echo   Welcome to FrameAligner. It needs to download a few things, only this once.
echo   Everything goes in this folder.
echo.
if defined FRAMEALIGNER_ADD_GPU goto install
if not defined NVIDIA goto install
echo   This PC has an NVIDIA graphics card. Which setup would you like?
echo.
echo     1  Standard, about 150 MB. Does everything, and is right for most people.
echo     2  Standard plus GPU alignment with RAFT, about 3 GB. An extra option for
echo        video that wobbles, such as worn tape or film.
echo.
echo   You can add it later with "Add GPU alignment".
echo.
set "ANSWER="
set /p "ANSWER=  Type 1 or 2 and press Enter [1]: "
if "%ANSWER:~0,1%"=="2" set "FRAMEALIGNER_ADD_GPU=1"
echo.

:install
echo   Downloading FrameAligner's parts...
echo.
if not exist "runtime" mkdir "runtime"
if not exist "runtime" goto cannot_write
if exist "runtime\installed.lock" del "runtime\installed.lock"
"tools\uv.exe" python install @PYTHON@
if %ERRORLEVEL% neq 0 goto failed
call :find_python
if not defined PY goto failed
"tools\uv.exe" pip install --python "%PY%" --system --break-system-packages --only-binary :all: --require-hashes -r "app\requirements.lock"
if %ERRORLEVEL% neq 0 goto failed
"%PY%" -c "import av, cv2, fastapi, uvicorn"
if %ERRORLEVEL% neq 0 goto failed
copy /y "app\requirements.lock" "runtime\installed.lock" >nul
if not defined FRAMEALIGNER_ADD_GPU goto tidy

:gpu
echo.
echo   Adding GPU alignment. This is about 3 GB, so it can take a while.
echo.
rem uv picks the PyTorch build that suits this card and its driver
"tools\uv.exe" pip install --python "%PY%" --system --break-system-packages --only-binary :all: --torch-backend auto "torch>=2.5" "torchvision>=0.20"
if %ERRORLEVEL% neq 0 goto no_gpu
"%PY%" -c "import sys, torch; sys.exit(not torch.cuda.is_available())"
if %ERRORLEVEL% neq 0 goto no_card
cd /d "%~dp0app"
"%PY%" -c "from framealigner.aligner import _get_raft_model; _get_raft_model()"
if %ERRORLEVEL% neq 0 goto no_gpu
cd /d "%~dp0"
echo installed> "runtime\gpu.txt"
echo.
echo   GPU alignment is ready. To use it, open Settings and set Fine warp to GPU RAFT.
goto tidy

:no_card
echo.
echo   PyTorch can't use a graphics card here. It needs an NVIDIA card with a recent
echo   driver. Update the driver, then run "Add GPU alignment" again.
goto without

:no_gpu
echo.
echo   GPU alignment could not be added. Check the connection and that 8 GB is free,
echo   then run "Add GPU alignment" to try again.

:without
echo   Everything else works without it.
echo.
cd /d "%~dp0"
pause

:tidy
set "FRAMEALIGNER_ADD_GPU="
if exist "runtime\cache" rmdir /s /q "runtime\cache"
echo.
echo   Ready.

:start
cd /d "%~dp0app"
"%PY%" app.py %*
if %ERRORLEVEL% neq 0 goto stopped
goto :eof

:find_python
set "PY="
for /d %%D in (runtime\python\cpython-@PYTHON@-*) do if exist "%%~fD\python.exe" set "PY=%%~fD\python.exe"
goto :eof

:not_extracted
echo.
echo   Some files are missing. If you opened this from inside the zip,
echo   right-click the zip, choose "Extract All", and start it from the new folder.
goto hold

:cannot_write
echo.
echo   This folder can't be written to. Move the FrameAligner folder somewhere else,
echo   such as Documents, and start it again.
goto hold

:failed
echo.
echo   Setup did not finish. Check the internet connection and free disk space,
echo   then start it again: it carries on where it stopped.
echo   If it keeps failing, send the text in this window to whoever gave you FrameAligner.
goto hold

:stopped
echo.
echo   FrameAligner stopped with an error. The text above says why.

:hold
echo.
pause
exit /b 1
