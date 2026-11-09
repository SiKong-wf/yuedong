@echo off
REM 仅启动 Agent 相关进程，适合单独调试；全链路启动请用仓库根目录的 start-services.bat
REM 前置中间件：Docker 中的 yuedong-postgres（PostgreSQL + pgvector）需已创建，脚本只负责 start
cd /d C:\Users\86189\Desktop\yuedong\agent
REM 首次运行复制 .env.example 为 .env，需自行填写 DEEPSEEK_API_KEY 等配置
if not exist .env copy .env.example .env
docker start yuedong-postgres >nul 2>&1
timeout /t 4 /nobreak >nul
REM 执行数据库迁移到最新版本，保证会话/记忆相关表结构就绪
.venv\Scripts\python.exe -m alembic upgrade head
REM 先起 MCP 工具服务（8091），供 Agent 通过 Streamable HTTP 调用
start "yuedong-mcp" cmd /c "%CD%\.venv\Scripts\python.exe -m app.mcp_server"
timeout /t 4 /nobreak >nul
REM 再起 Agent HTTP 服务（uvicorn，8090），前台运行便于查看日志
.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8090
