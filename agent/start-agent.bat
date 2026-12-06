@echo off
REM 启动悦动新一代 AI 运动教练（单进程 FastAPI，端口 8090）
REM 无需 PostgreSQL / RabbitMQ / 向量模型，直接启动即可
cd /d C:\Users\86189\Desktop\yuedong\agent
if not exist .env copy .env.example .env
.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8090
