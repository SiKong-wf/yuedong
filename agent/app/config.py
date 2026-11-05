from pathlib import Path
from urllib.parse import quote_plus

from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parents[1]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=BASE_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    deepseek_api_key: str = ""
    deepseek_base_url: str = "https://api.deepseek.com"
    deepseek_model: str = "deepseek-flash"
    gateway_base_url: str = "http://127.0.0.1:8080"
    chroma_dir: str = "data/chroma"
    knowledge_dir: str = "knowledge"
    model_dir: str = "data/models"
    embedding_model: str = "BAAI/bge-small-zh-v1.5"
    # 国内网络访问 huggingface 容易超时，默认走镜像
    hf_endpoint: str = "https://hf-mirror.com"
    mcp_host: str = "127.0.0.1"
    mcp_port: int = 8091
    mcp_url: str = "http://127.0.0.1:8091/mcp"
    agent_max_steps: int = 5
    request_timeout: float = 30.0

    mysql_host: str = "127.0.0.1"
    mysql_port: int = 3306
    mysql_user: str = "root"
    mysql_password: str = ""
    mysql_database: str = "yuedong_agent"

    chat_recent_messages: int = 12
    chat_max_context_chars: int = 12000
    generation_timeout_seconds: int = 120

    @property
    def chroma_path(self) -> Path:
        path = Path(self.chroma_dir)
        return path if path.is_absolute() else BASE_DIR / path

    @property
    def knowledge_path(self) -> Path:
        path = Path(self.knowledge_dir)
        return path if path.is_absolute() else BASE_DIR / path

    @property
    def model_path(self) -> Path:
        path = Path(self.model_dir)
        return path if path.is_absolute() else BASE_DIR / path

    @property
    def database_url(self) -> str:
        password = quote_plus(self.mysql_password)
        return (
            f"mysql+aiomysql://{self.mysql_user}:{password}"
            f"@{self.mysql_host}:{self.mysql_port}/{self.mysql_database}"
            "?charset=utf8mb4"
        )


settings = Settings()
