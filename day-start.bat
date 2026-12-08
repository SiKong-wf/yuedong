@echo off
REM ============================================================
REM  YueDong - local one-click launcher (independent windows)
REM  Agent v2: single FastAPI process on 8090 (no PostgreSQL needed)
REM  Idempotent: ports already listening are skipped.
REM ============================================================
setlocal enabledelayedexpansion
set BASE=%~dp0
if not defined JAVA_HOME set JAVA_HOME=D:\jdk\jdk-17.0.14
set PATH=%JAVA_HOME%\bin;%PATH%
if not defined YUEDONG_MW_DIR set YUEDONG_MW_DIR=D:\DevTools\middleware
set MW=%YUEDONG_MW_DIR%

echo ============ YueDong startup ============

echo [1/5] Middleware: Redis / RabbitMQ / Nacos ...
call :isport 6379
if "!RUN!"=="1" call "%MW%\start-redis.bat"
call :isport 5672
if "!RUN!"=="1" call "%MW%\start-rabbitmq.bat"
call :isport 8848
if "!RUN!"=="1" call "%MW%\start-nacos.bat"
call :waitport 6379 60
call :waitport 5672 120
call :waitport 8848 150

echo [2/5] Business services ...
call :isport 8081
if "!RUN!"=="1" start "yuedong-user" "%JAVA_HOME%\bin\java" -jar "%BASE%yuedong-user\target\yuedong-user-1.0.0.jar"
call :waitport 8081 120
call :isport 8082
if "!RUN!"=="1" start "yuedong-sport" "%JAVA_HOME%\bin\java" -jar "%BASE%yuedong-sport\target\yuedong-sport-1.0.0.jar"
call :isport 8083
if "!RUN!"=="1" start "yuedong-points" "%JAVA_HOME%\bin\java" -jar "%BASE%yuedong-points\target\yuedong-points-1.0.0.jar"
call :isport 8084
if "!RUN!"=="1" start "yuedong-product" "%JAVA_HOME%\bin\java" -jar "%BASE%yuedong-product\target\yuedong-product-1.0.0.jar"
call :waitport 8082 120
call :waitport 8083 120
call :waitport 8084 120

echo [3/5] Gateway ...
call :isport 8080
if "!RUN!"=="1" start "yuedong-gateway" "%JAVA_HOME%\bin\java" -jar "%BASE%yuedong-gateway\target\yuedong-gateway-1.0.0.jar"
call :waitport 8080 150

echo [4/5] AI coach agent v2 (single process 8090) ...
call :isport 8090
if "!RUN!"=="1" start "yuedong-agent" cmd /c "cd /d %BASE%agent && .venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8090"
call :waitport 8090 120

echo [5/5] Frontend ...
call :isport 5173
if "!RUN!"=="1" start "yuedong-web" cmd /c "cd /d %BASE%yuedong-web && npm run dev"
call :waitport 5173 120

echo.
echo ============================================
echo  READY
echo   Frontend  http://localhost:5173
echo   Gateway   http://127.0.0.1:8080
echo   Agent     http://127.0.0.1:8090/agent/health
echo   Nacos     http://127.0.0.1:8848/nacos/
echo   RabbitMQ  http://127.0.0.1:15672/  (guest/guest)
echo   Accounts  admin/admin123   user/user123
echo ============================================
echo.
echo Each service runs in its own window; closing it stops that service.
if not defined DAYSTART_NO_PAUSE pause
exit /b 0

REM Check whether port is already listening: RUN=0 running / RUN=1 needs start
:isport
set "RUN=1"
netstat -ano | findstr ":%~1 " | findstr LISTENING >nul 2>&1
if not errorlevel 1 (
    echo   - port %~1 already up, skip
    set "RUN=0"
)
exit /b 0

:waitport
set /a TRIES=%~2
:waitloop
netstat -ano | findstr ":%~1 " | findstr LISTENING >nul 2>&1
if not errorlevel 1 (
    echo   - port %~1 ready
    exit /b 0
)
set /a TRIES=TRIES-1
if !TRIES! leq 0 (
    echo   - [WARN] port %~1 timeout, check its window
    exit /b 0
)
timeout /t 2 /nobreak >nul
goto waitloop
