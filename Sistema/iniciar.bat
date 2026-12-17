@echo off
cd /d "%~dp0"
where py >nul 2>nul
if errorlevel 1 goto use_python
py -3 app.py %*
goto fin
:use_python
python app.py %*
:fin
pause
