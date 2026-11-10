@echo off
REM 仅启动 Agent 相关进程，适合单独调试；全链路启动请用仓库根目录的 start-services.bat
REM Phase 1 起拆成五个进程：Memory Service（唯一访问 yuedong_agent 库）、MCP 工具、
REM Data Expert（8093）、General Expert（8096）与对外 Coordinator（8090，/agent/**）。
REM Phase 2 再增加 Safety Expert（8094）与 Training Expert（8095）。
REM Phase 3 起 Memory 的 complete 在 RABBITMQ_ENABLED=true 时写事务性 outbox，
REM 由进程内 publisher/consumer 经 RabbitMQ 异步处理（失败退避，3 次后进 DLQ）。
REM 启动顺序：Memory -> MCP -> Data -> General -> Safety -> Training -> Coordinator，
REM Coordinator 依赖前六个；Safety/Training 依赖 Memory 的只读接口。
REM 前置中间件：Docker 中的 yuedong-postgres（PostgreSQL + pgvector）与
REM yuedong-rabbitmq（RabbitMQ 3-management，5672/15672）需已创建，脚本只负责 start
cd /d C:\Users\86189\Desktop\yuedong\agent
REM 首次运行复制 .env.example 为 .env，需自行填写 DEEPSEEK_API_KEY 等配置
if not exist .env copy .env.example .env
REM 确保 INTERNAL_TOKEN 可用：.env 里已有非空值就沿用，否则用本地开发默认值兜底，
REM 否则 Memory Service 的所有内部接口会直接返回 500（INTERNAL_TOKEN 未配置）
findstr /R /C:"^INTERNAL_TOKEN=." .env >nul 2>&1
if errorlevel 1 set INTERNAL_TOKEN=dev-internal-token
docker start yuedong-postgres >nul 2>&1
timeout /t 4 /nobreak >nul
REM 执行数据库迁移到最新版本，保证会话/记忆/知识库相关表结构就绪
.venv\Scripts\python.exe -m alembic upgrade head
REM Memory 的 outbox publisher/consumer 需要 RabbitMQ，先确保容器已启动再拉服务
docker start yuedong-rabbitmq >nul 2>&1
timeout /t 4 /nobreak >nul
REM 1. 先起 Memory Service（8092）：唯一访问 yuedong_agent 的进程，进程内托管记忆任务 worker；
REM    子进程把 SERVICE_NAME 改成 memory，避免与 Coordinator 的日志来源混淆；
REM    RABBITMQ_ENABLED=true 让 complete 改写 outbox 事件，而不是投递 agent_job
start "yuedong-memory" cmd /c "set SERVICE_NAME=memory&& set RABBITMQ_ENABLED=true&& %CD%\.venv\Scripts\python.exe -m uvicorn services.memory.main:app --host 127.0.0.1 --port 8092"
timeout /t 6 /nobreak >nul
REM 2. 再起 MCP 工具服务（8091），供 Data Expert 通过 Streamable HTTP 调用
start "yuedong-mcp" cmd /c "set SERVICE_NAME=mcp&& %CD%\.venv\Scripts\python.exe -m app.mcp_server"
timeout /t 4 /nobreak >nul
REM 3. Data Expert（8093）：业务只读工具，用户 JWT 只在这里使用
start "yuedong-data" cmd /c "set SERVICE_NAME=data&& %CD%\.venv\Scripts\python.exe -m uvicorn services.data.main:app --host 127.0.0.1 --port 8093"
timeout /t 3 /nobreak >nul
REM 4. General Expert（8096）：通用问答，不访问 MCP
start "yuedong-general" cmd /c "set SERVICE_NAME=general&& %CD%\.venv\Scripts\python.exe -m uvicorn services.general.main:app --host 127.0.0.1 --port 8096"
timeout /t 3 /nobreak >nul
REM 5. Safety Expert（8094）：伤病/风险判断，只读记忆与知识库
start "yuedong-safety" cmd /c "set SERVICE_NAME=safety&& %CD%\.venv\Scripts\python.exe -m uvicorn services.safety.main:app --host 127.0.0.1 --port 8094"
timeout /t 3 /nobreak >nul
REM 6. Training Expert（8095）：结构化训练计划
start "yuedong-training" cmd /c "set SERVICE_NAME=training&& %CD%\.venv\Scripts\python.exe -m uvicorn services.training.main:app --host 127.0.0.1 --port 8095"
timeout /t 3 /nobreak >nul
REM 7. 最后起 Coordinator（8090），前台运行便于查看日志
.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8090
