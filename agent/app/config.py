"""集中配置：从 agent/.env 读取，兼容旧环境变量名。"""

from pathlib import Path
from urllib.parse import quote_plus

from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parents[1]


class Settings(BaseSettings):
    """单进程 AI 运动教练配置；extra='ignore' 兼容旧 .env 中的多余键。"""

    model_config = SettingsConfigDict(
        env_file=BASE_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    deepseek_api_key: str = ""
    deepseek_base_url: str = "https://api.deepseek.com"
    deepseek_model: str = "deepseek-chat"

    # 业务后端网关地址，所有业务读/写通过它访问
    gateway_base_url: str = "http://127.0.0.1:8080"
    # 与 yuedong-gateway 的 RATE_LIMIT_INTERNAL_SOURCE_TOKEN 对齐，跳过 Layer 1 边缘 IP 40 QPS 防洪（仍受 JWT 与 userId 限流）
    gateway_internal_source_token: str = ""
    gateway_max_connections: int = 200
    gateway_max_keepalive_connections: int = 50

    # MySQL 8 无状态存储配置（独立库 yuedong_coach，刻意不继承旧 .env 中的 MYSQL_DATABASE=yuedong_agent）
    coach_mysql_url: str = ""
    mysql_host: str = "127.0.0.1"
    mysql_port: int = 3306
    mysql_user: str = "root"
    mysql_password: str = ""
    coach_mysql_database: str = "yuedong_coach"
    mysql_pool_size: int = 10
    mysql_max_overflow: int = 20
    mysql_pool_recycle: int = 1800
    mysql_pool_timeout: float = 10.0

    # Redis 7 协调层配置（仅用于锁/脏队列/配额/3s 脉搏防连点，严禁缓存 health/plan/note）
    coach_redis_url: str = ""
    redis_host: str = "127.0.0.1"
    redis_port: int = 6379
    redis_password: str = ""
    redis_db: int = 0
    redis_key_prefix: str = "yuedong:coach"
    redis_socket_timeout: float = 2.0

    # 静态知识路径与遗留数据/日志路径（agent/knowledge/*.md 继续随代码打包做纯内存混合 RAG）
    data_dir: str = "coach_data"
    knowledge_dir: str = "knowledge"
    # RAG P0：去词典诚实基线实测 hybrid_rerank(无概念词典) 最优（68 题 R@1 92.6%），故默认用 hybrid_rerank
    # 且默认关闭手写 DOMAIN_CONCEPTS（旧词典按旧评测集编写，扩库后反而伤召回）
    rag_mode: str = "hybrid_rerank"
    rag_refuse_threshold: float = 0.34
    rag_use_dense: bool = False
    rag_use_reranker: bool = False
    rag_use_concepts: bool = False

    # 外部 Embedding / Rerank API（支持 SiliconFlow / 阿里云百炼 / Jina 等 OpenAI 兼容网关）
    rag_embedding_api_key: str = ""
    rag_embedding_base_url: str = ""
    rag_embedding_model: str = "BAAI/bge-m3"
    rag_rerank_api_key: str = ""
    rag_rerank_base_url: str = ""
    rag_rerank_model: str = "BAAI/bge-reranker-v2-m3"
    rag_rerank_provider: str = "openai_compat"  # openai_compat | siliconflow | jina | dashscope
    rag_api_timeout_sec: float = 4.0
    rag_cache_dir: str = "rag_cache"

    # Trace v1 配置（默认 stdout 脱盘结构化 JSON，可选 file/both 写独立日志目录，绝不写核心 MySQL）
    trace_enabled: bool = True
    trace_sink: str = "stdout"  # stdout | file | both
    trace_log_dir: str = ""
    trace_max_preview_chars: int = 200

    # 对话与工具循环控制
    agent_max_steps: int = 8
    request_timeout: float = 30.0
    gateway_timeout: float = 10.0
    chat_turn_timeout_seconds: float = 180.0
    chat_gen_lock_ttl_seconds: int = 200
    chat_persist_timeout_seconds: float = 5.0
    chat_recent_messages: int = 24
    chat_max_context_chars: int = 20000

    # 工具结果外置存储与按需回查（跟随上下文窗口同生共死，不做按时间过期）
    tool_recall_enabled: bool = True
    tool_recall_max_payload_chars: int = 6000
    tool_recall_max_index_items: int = 10

    # 记忆目录、后台闲置整理与淘汰配置
    memory_index_max_lines: int = 30
    memory_index_max_chars: int = 2000
    memory_idle_minutes: int = 20
    memory_min_new_user_turns: int = 2
    memory_retire_unused_days: int = 45
    memory_worker_enabled: bool = True
    memory_scan_interval_seconds: int = 300
    memory_dirty_reconcile_interval_seconds: int = 1800
    memory_stale_sweep_interval_seconds: int = 86400
    memory_worker_max_concurrency: int = 4
    memory_user_pass_timeout_seconds: float = 60.0
    memory_daily_max_extractions_per_user: int = 10
    action_ticket_ttl_seconds: int = 900
    pulse_cache_ttl_seconds: int = 3

    # 优雅停机排水配置：draining=True -> /agent/health 返 503 -> 预摘流宽限期 -> 等在途 SSE 收尾 -> 关池
    shutdown_pre_drain_seconds: float = 20.0
    shutdown_stream_drain_timeout_seconds: float = 60.0

    @property
    def resolved_mysql_url(self) -> str:
        if self.coach_mysql_url.strip():
            return self.coach_mysql_url.strip()
        user = quote_plus(self.mysql_user)
        pwd = quote_plus(self.mysql_password)
        auth = f"{user}:{pwd}" if self.mysql_password else user
        return f"mysql+aiomysql://{auth}@{self.mysql_host}:{self.mysql_port}/{self.coach_mysql_database}?charset=utf8mb4"

    @property
    def resolved_redis_url(self) -> str:
        if self.coach_redis_url.strip():
            return self.coach_redis_url.strip()
        if self.redis_password:
            pwd = quote_plus(self.redis_password)
            return f"redis://:{pwd}@{self.redis_host}:{self.redis_port}/{self.redis_db}"
        return f"redis://{self.redis_host}:{self.redis_port}/{self.redis_db}"

    @property
    def data_path(self) -> Path:
        path = Path(self.data_dir)
        return path if path.is_absolute() else BASE_DIR / path

    @property
    def trace_log_path(self) -> Path:
        if self.trace_log_dir.strip():
            path = Path(self.trace_log_dir.strip())
            return path if path.is_absolute() else BASE_DIR / path
        return self.data_path / "traces"

    @property
    def knowledge_path(self) -> Path:
        path = Path(self.knowledge_dir)
        return path if path.is_absolute() else BASE_DIR / path

    @property
    def rag_cache_path(self) -> Path:
        path = Path(self.rag_cache_dir)
        return path if path.is_absolute() else self.data_path / path


settings = Settings()
