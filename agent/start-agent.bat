@echo off
cd /d C:\Users\86189\Desktop\yuedong\agent
if not exist .env copy .env.example .env
docker start yuedong-postgres >nul 2>&1
timeout /t 4 /nobreak >nul
.venv\Scripts\python.exe -m alembic upgrade head
start "yuedong-mcp" cmd /c "%CD%\.venv\Scripts\python.exe -m app.mcp_server"
timeout /t 4 /nobreak >nul
.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8090
