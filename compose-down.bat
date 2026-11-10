@echo off
setlocal
cd /d %~dp0
if not exist .env.compose (
  echo .env.compose not found
  exit /b 1
)
docker compose --env-file .env.compose down
endlocal
