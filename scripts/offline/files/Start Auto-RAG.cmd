@echo off
setlocal
set "HERE=%~dp0"
if not exist "%HERE%app\autorag_staging\python\python.exe" goto missing
if not exist "%HERE%app\start.py" goto missing
"%HERE%app\autorag_staging\python\python.exe" -I -B "%HERE%app\start.py" %*
exit /b %errorlevel%
:missing
echo Auto-RAG cannot start: part of its folder is missing. Copy the whole Auto-RAG folder again.
if not defined AUTORAG_QUIET pause
exit /b 1
