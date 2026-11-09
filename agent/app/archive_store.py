"""归档对象存储抽象：本地文件系统或 S3 兼容对象存储。

在架构中的角色：会话归档只负责“把压缩后的快照写出去”，具体落盘位置由该模块决定，
archive_service 不关心底层是磁盘还是对象存储。

被谁调用：memory/archive_service.py（写入快照与清单）、memory/maintenance.py（过期删除）。
依赖：config.settings（archive_backend/archive_path/s3_*）。
"""

import logging
from pathlib import Path
from typing import Protocol

from .config import settings

logger = logging.getLogger(__name__)


class ArchiveStore(Protocol):
    """归档存储接口：按 key 写入/删除整块字节。"""

    def put(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> None: ...

    def delete(self, key: str) -> None: ...


class LocalArchiveStore:
    """本地目录存储，key 视为相对路径。"""

    def __init__(self, base: Path) -> None:
        """指定归档根目录并确保其存在。"""
        self.base = base
        self.base.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        """解析 key 并做目录穿越校验，防止 ../ 写到归档目录之外。"""
        path = (self.base / key).resolve()
        base = self.base.resolve()
        if base != path and base not in path.parents:
            raise ValueError("非法归档路径")
        return path

    def put(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> None:
        """先写临时文件再原子替换，避免读到写了一半的归档。"""
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(path.suffix + ".tmp")
        temp.write_bytes(data)
        temp.replace(path)

    def delete(self, key: str) -> None:
        """删除对象；不存在时视为成功（幂等）。"""
        self._path(key).unlink(missing_ok=True)


class S3ArchiveStore:
    """S3 兼容存储（MinIO 等自建服务通过 endpoint_url 与 path 风格寻址）。"""

    def __init__(self) -> None:
        """按配置创建 S3 客户端；缺少 bucket 配置时抛 ValueError。"""
        if not settings.s3_bucket:
            raise ValueError("ARCHIVE_BACKEND=s3 但未配置 S3_BUCKET")
        import boto3
        from botocore.config import Config

        self.bucket = settings.s3_bucket
        self.client = boto3.client(
            "s3",
            endpoint_url=settings.s3_endpoint or None,
            region_name=settings.s3_region or None,
            aws_access_key_id=settings.s3_access_key or None,
            aws_secret_access_key=settings.s3_secret_key or None,
            # 自建 MinIO 不支持 virtual-host 风格，必须用 path 寻址
            config=Config(s3={"addressing_style": "path"}) if settings.s3_endpoint else None,
        )

    def put(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> None:
        """上传整个对象。"""
        self.client.put_object(
            Bucket=self.bucket,
            Key=key,
            Body=data,
            ContentType=content_type,
        )

    def delete(self, key: str) -> None:
        """删除对象（S3 删除不存在的 key 也返回成功）。"""
        self.client.delete_object(Bucket=self.bucket, Key=key)


def get_archive_store() -> ArchiveStore:
    """按配置返回归档存储；S3 初始化失败时降级到本地磁盘并记录异常。"""
    if settings.archive_backend.lower() == "s3":
        try:
            return S3ArchiveStore()
        except Exception:
            logger.exception("S3 归档初始化失败，回退到本地归档")
    return LocalArchiveStore(settings.archive_path)
