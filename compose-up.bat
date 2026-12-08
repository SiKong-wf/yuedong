@echo off
setlocal
cd /d %~dp0
if not exist .env.compose copy .env.compose.example .env.compose
docker compose --env-file .env.compose up -d --build --wait --wait-timeout 300
if errorlevel 1 exit /b 1
docker compose --env-file .env.compose ps
echo.
echo AI Coach v2: http://127.0.0.1:8090/agent/health (或 .env.compose 的 COACH_HOST_PORT)
endlocal
