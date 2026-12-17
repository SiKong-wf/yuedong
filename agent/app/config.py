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

    # 文件记忆与静态知识路径
    data_dir: str = "coach_data"
    knowledge_dir: str = "knowledge"
    rag_mode: str = "hybrid_rerank"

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
    action_ticket_ttl_seconds: int = 900

    @property
    def data_path(self) -> Path:
        path = Path(self.data_dir)
        return path if path.is_absolute() else BASE_DIR / path

    @property
    def knowledge_path(self) -> Path:
        path = Path(self.knowledge_dir)
        return path if path.is_absolute() else BASE_DIR / path


settings = Settings()
