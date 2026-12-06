@echo off
REM 一键启动悦动本地全链路：四个 Java 业务服务、网关、单进程 AI 教练（8090）、前端（5173）
REM 前置中间件（需提前运行）：MySQL 3306、Redis 6379、RabbitMQ 5672（供 Java 计分事件）、Nacos 8848
set BASE=C:\Users\86189\Desktop\yuedong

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

REM 新一代单进程 AI 运动教练（8090，无需 Postgres 与 Agent 侧 MQ）
start "yuedong-coach" cmd /c "cd /d %BASE%\agent && if not exist .env copy .env.example .env && .venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8090"
timeout /t 2 /nobreak >nul

start "yuedong-web" cmd /c "cd /d %BASE%\yuedong-web && npm run dev"

echo Services start commands issued.
echo Frontend: http://127.0.0.1:5173
pause
