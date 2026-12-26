"""集中配置：从 agent/.env 读取，兼容旧环境变量名。"""

from pathlib import Path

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

    # 文件记忆与静态知识路径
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

    # Trace v1 配置
    trace_enabled: bool = True
    trace_max_preview_chars: int = 200

    # 对话与工具循环控制
    agent_max_steps: int = 8
    request_timeout: float = 30.0
    gateway_timeout: float = 10.0
    chat_recent_messages: int = 24
    chat_max_context_chars: int = 16000

    # 记忆目录、后台闲置整理与淘汰配置
    memory_index_max_lines: int = 30
    memory_index_max_chars: int = 2000
    memory_idle_minutes: int = 20
    memory_min_new_user_turns: int = 2
    memory_retire_unused_days: int = 45
    memory_worker_enabled: bool = True
    memory_scan_interval_seconds: int = 300
    memory_stale_sweep_interval_seconds: int = 86400
    memory_worker_max_concurrency: int = 4
    memory_user_pass_timeout_seconds: float = 60.0
    memory_daily_max_extractions_per_user: int = 10
    action_ticket_ttl_seconds: int = 900

    @property
    def data_path(self) -> Path:
        path = Path(self.data_dir)
        return path if path.is_absolute() else BASE_DIR / path

    @property
    def knowledge_path(self) -> Path:
        path = Path(self.knowledge_dir)
        return path if path.is_absolute() else BASE_DIR / path

    @property
    def rag_cache_path(self) -> Path:
        path = Path(self.rag_cache_dir)
        return path if path.is_absolute() else self.data_path / path


settings = Settings()
