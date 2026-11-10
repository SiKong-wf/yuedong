@echo off
setlocal
cd /d %~dp0
if not exist .env.compose copy .env.compose.example .env.compose
docker compose --env-file .env.compose up -d --build --wait --wait-timeout 300
if errorlevel 1 exit /b 1
docker compose --env-file .env.compose ps
echo.
echo Coordinator: http://127.0.0.1:8090 (或 .env.compose 的 COORDINATOR_HOST_PORT)
echo RabbitMQ:   http://127.0.0.1:15672 (guest/guest，或 .env.compose 的端口)
endlocal
