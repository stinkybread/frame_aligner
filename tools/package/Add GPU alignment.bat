@echo off
rem Adds PyTorch and the RAFT model to FrameAligner, then starts it.
set "FRAMEALIGNER_ADD_GPU=1"
call "%~dp0Start FrameAligner.bat"
