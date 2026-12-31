@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo 请按 README.md 的说明创建虚拟环境并安装 requirements-local.txt。
    pause
    exit /b 1
)
".venv\Scripts\python.exe" -B local_app.py
if errorlevel 1 pause
endlocal
