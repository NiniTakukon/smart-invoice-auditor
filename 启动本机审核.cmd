@echo off
setlocal
set "STREAMLIT_SERVER_SHOW_EMAIL_PROMPT=false"
chcp 65001 >nul
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo 请按 README.md 的说明创建虚拟环境并安装 requirements-local.txt。
    pause
    exit /b 1
)
".venv\Scripts\python.exe" -B -m streamlit run local_app.py --server.address=127.0.0.1 --server.headless=false --browser.serverAddress=127.0.0.1
if errorlevel 1 pause
endlocal
