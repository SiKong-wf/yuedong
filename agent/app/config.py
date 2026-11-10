"""集中配置：用 pydantic-settings 从 agent/.env 读取，字段名即环境变量名（大写）。

在架构中的角色：所有模块的唯一配置来源，包括 LLM 接入、MCP 地址、PostgreSQL 连接、
上下文预算、长期记忆阈值和归档策略。默认值面向本地开发，生产通过环境变量覆盖。

被谁调用：几乎全部 agent 模块（settings 单例由 import 时创建）。
"""

from pathlib import Path
from urllib.parse import quote_plus

from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parents[1]


class Settings(BaseSettings):
    """应用配置；extra="ignore" 允许 .env 里存在其它服务的变量。"""

    model_config = SettingsConfigDict(
        env_file=BASE_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    deepseek_api_key: str = ""
    deepseek_base_url: str = "https://api.deepseek.com"
    deepseek_model: str = "deepseek-flash"
    # 业务后端网关地址，MCP 工具通过它访问积分/排名/商品等接口
    gateway_base_url: str = "http://127.0.0.1:8080"
    knowledge_dir: str = "knowledge"
    model_dir: str = "data/models"
    embedding_model: str = "BAAI/bge-small-zh-v1.5"
    # 国内网络访问 huggingface 容易超时，默认走镜像
    hf_endpoint: str = "https://hf-mirror.com"
    mcp_host: str = "127.0.0.1"
    mcp_port: int = 8091
    mcp_url: str = "http://127.0.0.1:8091/mcp"
    # 单次回答允许的最大 LLM/工具往返轮数，防止工具循环失控
    agent_max_steps: int = 5
    request_timeout: float = 30.0
    # 各专家初始超时预算；后续按真实 P95 调整
    router_timeout: float = 5.0
    data_timeout: float = 10.0
    general_timeout: float = 10.0
    safety_timeout: float = 8.0
    training_timeout: float = 20.0

    # 多 Agent 拆分：服务间互调用同一内部 token 鉴权，为空时拒绝所有内部调用
    internal_token: str = ""
    memory_service_url: str = "http://127.0.0.1:8092"
    data_service_url: str = "http://127.0.0.1:8093"
    safety_service_url: str = "http://127.0.0.1:8094"
    training_service_url: str = "http://127.0.0.1:8095"
    general_service_url: str = "http://127.0.0.1:8096"
    # 当前进程身份，用于日志与请求来源追踪
    service_name: str = "coordinator"
    # Memory Service 是否在进程内启动记忆任务 worker；测试或纯 API 部署可关闭
    memory_worker_enabled: bool = True
    # 启动时后台预热知识库向量；关闭后检索依赖已有 knowledge_chunk 数据
    knowledge_ingest_on_startup: bool = True
    # outbox publisher 单条事件最大尝试次数，达到后标记 failed 不再重试
    outbox_max_attempts: int = 3

    postgres_host: str = "127.0.0.1"
    postgres_port: int = 5432
    postgres_user: str = "yuedong"
    postgres_password: str = ""
    postgres_database: str = "yuedong_agent"

    # L1 上下文预算：最近消息条数与总字符上限，超出后从最旧的消息开始丢弃
    chat_recent_messages: int = 12
    chat_max_context_chars: int = 12000
    # 生成锁超过该时长视为陈旧，允许下一个请求抢占
    generation_lease_seconds: int = 90
    generation_heartbeat_seconds: int = 30

    summary_every_messages: int = 8
    # 长期记忆召回：语义距离上限 + 置信度下限，双阈值过滤低质量召回
    memory_top_k: int = 5
    memory_max_distance: float = 0.65
    memory_min_confidence: float = 0.60
    # 相似度超过该阈值才认为是同一事实，可合并
    memory_consolidate_threshold: float = 0.94
    # 抽取上下文：最近变更 + 相关召回 + 全量 key
    memory_extract_recent_k: int = 5
    memory_extract_relevant_k: int = 10
    memory_extract_key_limit: int = 200
    memory_extract_max_distance: float = 0.75
    memory_extract_context_max_chars: int = 10000
    # forget 候选召回
    forget_candidate_limit: int = 5
    forget_trgm_threshold: float = 0.25
    forget_auto_delete_score: float = 0.90
    # 衰减：90 天未访问开始降权，30 天为一个衰减周期，置信度不低于 0.30
    memory_decay_after_days: int = 90
    memory_decay_interval_days: int = 30
    memory_min_confidence_floor: float = 0.30
    memory_maintenance_interval_seconds: int = 3600
    memory_consolidate_interval_seconds: int = 21600

    # RabbitMQ / outbox：本地开发可关闭，启用后 complete 写 outbox 而不是 agent_job
    rabbitmq_enabled: bool = False
    rabbitmq_url: str = "amqp://guest:guest@127.0.0.1:5672/"
    rabbitmq_exchange: str = "agent.events"
    rabbitmq_queue: str = "agent.events.memory"
    rabbitmq_dlq: str = "agent.events.dlq"
    outbox_poll_seconds: float = 2.0
    outbox_batch_size: int = 20

    archive_backend: str = "local"
    archive_dir: str = "data/archive"
    # 归档文件保留天数，以及会话空闲多久后自动归档
    archive_retention_days: int = 365
    archive_idle_days: int = 7
    s3_endpoint: str = ""
    s3_bucket: str = ""
    s3_region: str = ""
    s3_access_key: str = ""
    s3_secret_key: str = ""

    @property
    def knowledge_path(self) -> Path:
        """知识库目录绝对路径（相对路径基于 agent/ 根目录）。"""
        path = Path(self.knowledge_dir)
        return path if path.is_absolute() else BASE_DIR / path

    @property
    def model_path(self) -> Path:
        """向量模型缓存目录绝对路径。"""
        path = Path(self.model_dir)
        return path if path.is_absolute() else BASE_DIR / path

    @property
    def archive_path(self) -> Path:
        """本地归档根目录绝对路径。"""
        path = Path(self.archive_dir)
        return path if path.is_absolute() else BASE_DIR / path

    @property
    def database_url(self) -> str:
        """拼接 asyncpg 连接串；密码做 URL 转义以兼容特殊字符。"""
        password = quote_plus(self.postgres_password)
        return (
            f"postgresql+asyncpg://{self.postgres_user}:{password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_database}"
        )


settings = Settings()
