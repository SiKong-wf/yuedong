@echo off
set BASE=C:\Users\86189\Desktop\yuedong

rem Agent 使用 PostgreSQL + pgvector，容器需提前创建
docker start yuedong-postgres >nul 2>&1
timeout /t 4 /nobreak >nul

start "yuedong-user" java -jar %BASE%\yuedong-user\target\yuedong-user-1.0.0.jar
timeout /t 6 /nobreak >nul
start "yuedong-sport" java -jar %BASE%\yuedong-sport\target\yuedong-sport-1.0.0.jar
timeout /t 6 /nobreak >nul
start "yuedong-points" java -jar %BASE%\yuedong-points\target\yuedong-points-1.0.0.jar
timeout /t 6 /nobreak >nul
start "yuedong-product" java -jar %BASE%\yuedong-product\target\yuedong-product-1.0.0.jar
timeout /t 6 /nobreak >nul
start "yuedong-gateway" java -jar %BASE%\yuedong-gateway\target\yuedong-gateway-1.0.0.jar
timeout /t 8 /nobreak >nul
start "yuedong-mcp" cmd /c "cd /d %BASE%\agent && if not exist .env copy .env.example .env && .venv\Scripts\python.exe -m alembic upgrade head && .venv\Scripts\python.exe -m app.mcp_server"
timeout /t 4 /nobreak >nul
start "yuedong-agent" cmd /c "cd /d %BASE%\agent && .venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8090"
timeout /t 3 /nobreak >nul
start "yuedong-web" cmd /c "cd /d %BASE%\yuedong-web && npm run dev"

echo Services start commands issued.
echo Frontend: http://127.0.0.1:5173
pause
