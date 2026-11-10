@echo off
REM 一键启动本地全链路，启动顺序：四个业务服务、网关、Agent(Memory/MCP/Data/General/Safety/Training/Coordinator)、前端
REM 前置中间件（需提前安装并运行，本脚本不负责启动）：
REM   MySQL 3306（四个业务库）、Redis 6379（榜单/签到/限流）、RabbitMQ 5672（计分消息）
REM   Nacos 8848（服务注册）、Node.js（前端 npm run dev）
REM 前置条件：已执行 mvn clean package，各模块 target 下存在可执行 jar
set BASE=C:\Users\86189\Desktop\yuedong

rem Agent 使用 PostgreSQL + pgvector，容器需提前创建
docker start yuedong-postgres >nul 2>&1
timeout /t 4 /nobreak >nul

rem Agent 的 outbox 事件链路需要 RabbitMQ；容器未创建时先按 README 创建，容器不存在则本行静默失败
rem（已用 D:\DevTools\middleware 自带的 RabbitMQ 时可直接复用同一地址 5672，无需另起容器）
docker start yuedong-rabbitmq >nul 2>&1
timeout /t 4 /nobreak >nul

REM 先起用户服务：其他服务启动时会通过 Feign 调用它
start "yuedong-user" java -jar %BASE%\yuedong-user\target\yuedong-user-1.0.0.jar
timeout /t 6 /nobreak >nul
REM 运动服务：依赖 MySQL 与 RabbitMQ，负责投递计分消息
start "yuedong-sport" java -jar %BASE%\yuedong-sport\target\yuedong-sport-1.0.0.jar
timeout /t 6 /nobreak >nul
REM 积分服务：消费运动消息，依赖 Redis 维护签到与实时榜单
start "yuedong-points" java -jar %BASE%\yuedong-points\target\yuedong-points-1.0.0.jar
timeout /t 6 /nobreak >nul
REM 商品服务：商品、优惠券与订单
start "yuedong-product" java -jar %BASE%\yuedong-product\target\yuedong-product-1.0.0.jar
timeout /t 6 /nobreak >nul
REM 网关最后启动：此时四个下游均已注册到 Nacos，避免首次路由 503
start "yuedong-gateway" java -jar %BASE%\yuedong-gateway\target\yuedong-gateway-1.0.0.jar
timeout /t 8 /nobreak >nul
REM Memory Service（8092）：唯一访问 yuedong_agent 库，先迁移再启动，Coordinator 依赖它；
REM RABBITMQ_ENABLED=true 让 complete 改写 outbox，由 publisher/consumer 异步消费
start "yuedong-memory" cmd /c "cd /d %BASE%\agent && if not exist .env copy .env.example .env && set RABBITMQ_ENABLED=true&& .venv\Scripts\python.exe -m alembic upgrade head && .venv\Scripts\python.exe -m uvicorn services.memory.main:app --host 127.0.0.1 --port 8092"
timeout /t 4 /nobreak >nul
REM MCP 工具服务（8091）：知识库与业务工具
start "yuedong-mcp" cmd /c "cd /d %BASE%\agent && .venv\Scripts\python.exe -m app.mcp_server"
timeout /t 4 /nobreak >nul
REM Data Expert（8093）：只读业务数据
start "yuedong-data" cmd /c "cd /d %BASE%\agent && .venv\Scripts\python.exe -m uvicorn services.data.main:app --host 127.0.0.1 --port 8093"
timeout /t 3 /nobreak >nul
REM General Expert（8096）：通用问答
start "yuedong-general" cmd /c "cd /d %BASE%\agent && .venv\Scripts\python.exe -m uvicorn services.general.main:app --host 127.0.0.1 --port 8096"
timeout /t 3 /nobreak >nul
REM Safety Expert（8094）：安全评估
start "yuedong-safety" cmd /c "cd /d %BASE%\agent && .venv\Scripts\python.exe -m uvicorn services.safety.main:app --host 127.0.0.1 --port 8094"
timeout /t 3 /nobreak >nul
REM Training Expert（8095）：训练计划
start "yuedong-training" cmd /c "cd /d %BASE%\agent && .venv\Scripts\python.exe -m uvicorn services.training.main:app --host 127.0.0.1 --port 8095"
timeout /t 3 /nobreak >nul
REM Agent HTTP 服务（uvicorn，8090），网关通过 /agent/** 转发到这里
start "yuedong-agent" cmd /c "cd /d %BASE%\agent && .venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8090"
timeout /t 3 /nobreak >nul
REM 前端开发服务器（Vite，5173），接口请求走网关 8080
start "yuedong-web" cmd /c "cd /d %BASE%\yuedong-web && npm run dev"

echo Services start commands issued.
echo Frontend: http://127.0.0.1:5173
pause
