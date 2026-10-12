@echo off
rem Start ReelCutter and open it in the browser. Close this window to stop.
cd /d "%~dp0"
set PATH=%PATH%;%USERPROFILE%\.local\bin
start "" cmd /c "timeout /t 4 >nul & start http://localhost:8501"
where python >nul 2>nul && (python -m streamlit run app.py) || (py -m streamlit run app.py)
pause
