from pathlib import Path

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


settings = Settings()
