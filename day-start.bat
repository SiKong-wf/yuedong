@echo off
chcp 65001 >nul
REM ============================================================
REM 悦动 · 本地一键启动（独立窗口，不依附任何 AI 会话）
REM 适配 2026-12-06 起的 Agent v2：单进程 FastAPI（8090），
REM 不再需要 PostgreSQL / RabbitMQ 的 Agent 侧依赖、不再跑 alembic。
REM 幂等：端口已在监听则跳过，可重复双击。
REM ============================================================
setlocal enabledelayedexpansion
set BASE=%~dp0
set JAVA_HOME=D:\jdk\jdk-17.0.14
set PATH=%JAVA_HOME%\bin;%PATH%
set MW=D:\DevTools\middleware

echo ================ 悦动本地启动 ================

echo [1/5] 启动中间件（Redis / RabbitMQ / Nacos）...
call :isport 6379
if "!RUN!"=="1" call "%MW%\start-redis.bat"
call :isport 5672
if "!RUN!"=="1" call "%MW%\start-rabbitmq.bat"
call :isport 8848
if "!RUN!"=="1" call "%MW%\start-nacos.bat"
call :waitport 6379 60
call :waitport 5672 120
call :waitport 8848 150

echo [2/5] 四个业务服务...
call :isport 8081
if "!RUN!"=="1" start "yuedong-user" "%JAVA_HOME%\bin\java" -jar "%BASE%yuedong-user\target\yuedong-user-1.0.0.jar"
call :waitport 8081 120
call :isport 8082
if "!RUN!"=="1" start "yuedong-sport" "%JAVA_HOME%\bin\java" -jar "%BASE%yuedong-sport\target\yuedong-sport-1.0.0.jar"
call :isport 8083
if "!RUN!"=="1" start "yuedong-points" "%JAVA_HOME%\bin\java" -jar "%BASE%yuedong-points\target\yuedong-points-1.0.0.jar"
call :isport 8084
if "!RUN%"=="1" start "yuedong-product" "%JAVA_HOME%\bin\java" -jar "%BASE%yuedong-product\target\yuedong-product-1.0.0.jar"
call :waitport 8082 120
call :waitport 8083 120
call :waitport 8084 120

echo [3/5] 网关...
call :isport 8080
if "!RUN!"=="1" start "yuedong-gateway" "%JAVA_HOME%\bin\java" -jar "%BASE%yuedong-gateway\target\yuedong-gateway-1.0.0.jar"
call :waitport 8080 150

echo [4/5] AI 教练 Agent v2（单进程 8090）...
call :isport 8090
if "!RUN!"=="1" start "yuedong-agent" cmd /c "cd /d %BASE%agent && .venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8090"
call :waitport 8090 120

echo [5/5] 前端...
call :isport 5173
if "!RUN!"=="1" start "yuedong-web" cmd /c "cd /d %BASE%yuedong-web && npm run dev"
call :waitport 5173 120

echo.
echo ============================================
echo  启动完成
echo   前端        http://localhost:5173
echo   网关        http://127.0.0.1:8080
echo   Agent       http://127.0.0.1:8090/agent/health
echo   Nacos       http://127.0.0.1:8848/nacos/
echo   RabbitMQ    http://127.0.0.1:15672/  (guest/guest)
echo   演示账号    admin/admin123   user/user123
echo ============================================
echo.
echo 提示：各服务在独立窗口运行，关闭窗口即停止对应服务。
pause
exit /b 0

REM 检查端口是否已监听：RUN=0 已运行 / RUN=1 需要启动
:isport
set "RUN=1"
netstat -ano | findstr ":%~1 " | findstr LISTENING >nul 2>&1
if not errorlevel 1 (
    echo   - 端口 %~1 已在运行，跳过
    set "RUN=0"
)
exit /b 0

:waitport
set /a TRIES=%~2
:waitloop
netstat -ano | findstr ":%~1 " | findstr LISTENING >nul 2>&1
if not errorlevel 1 (
    echo   - 端口 %~1 就绪
    exit /b 0
)
set /a TRIES=TRIES-1
if !TRIES! leq 0 (
    echo   - [警告] 端口 %~1 等待超时，请查看对应窗口
    exit /b 0
)
timeout /t 2 /nobreak >nul
goto waitloop
