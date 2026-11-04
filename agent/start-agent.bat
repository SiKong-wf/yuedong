@echo off
cd /d C:\Users\86189\Desktop\yuedong\agent
if not exist .env copy .env.example .env
.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8090
