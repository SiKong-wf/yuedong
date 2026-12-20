"""yuedong-ops-mcp 确定性安全护栏（路径白名单 + 只读 SQL 词法守门 + 行数上限）。

所有红线写在 Python 代码里，绝不靠提示词祈祷：
1. 路径白名单：仅允许访问 users / traces / knowledge / eval_results / ops_cases / reports 六类目录；
   硬拒绝 `..`、绝对路径注入、符号链接逃逸、`.env`、`.dsh` 等敏感目标；
2. SQL 词法守门：禁止 DDL/DML/多语句/注释注入/SELECT password；
3. 行数上限：单次查询最多返回 MAX_QUERY_ROWS=200 行。
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from app.config import BASE_DIR, settings

MAX_QUERY_ROWS = 200

_FORBIDDEN_NAME_RE = re.compile(r"(^\.env($|\.)|^\.dsh$|\.key$|\.pem$|id_rsa)", re.IGNORECASE)
_FORBIDDEN_SQL_RE = re.compile(
    r"(--|/\*|\*/|;|\b(DROP|DELETE|UPDATE|INSERT|ALTER|TRUNCATE|CREATE|REPLACE|GRANT|REVOKE|LOAD_FILE|OUTFILE|DUMPFILE|SET\s+GLOBAL)\b)",
    re.IGNORECASE,
)
_PASSWORD_COL_RE = re.compile(r"\bpassword\b", re.IGNORECASE)
_SAFE_SLUG_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$")


class GuardViolation(ValueError):
    """安全护栏硬拒绝异常。"""

    def __init__(self, message: str, *, error_code: str = "FORBIDDEN") -> None:
        super().__init__(message)
        self.error_code = error_code


def allowed_roots() -> dict[str, Path]:
    """返回当前生效的 6 个白名单根目录（随 settings.data_dir / knowledge_dir 及可选环境变量动态解析）。"""
    cases_override = (os.environ.get("YUEDONG_OPS_CASES_DIR") or "").strip()
    return {
        "users": (settings.data_path / "users").resolve(),
        "traces": (settings.data_path / "traces").resolve(),
        "knowledge": settings.knowledge_path.resolve(),
        "eval_results": (BASE_DIR / "evals" / "results").resolve(),
        "ops_cases": Path(cases_override).resolve() if cases_override else (BASE_DIR / "ops_cases").resolve(),
        "reports": (BASE_DIR / "reports").resolve(),
    }


def safe_ops_path(root_kind: str, *parts: str, must_exist: bool = False) -> Path:
    """将相对路径段解析到指定白名单根内，阻断目录穿越、绝对路径、符号链接逃逸与敏感文件名。"""
    roots = allowed_roots()
    if root_kind not in roots:
        raise GuardViolation(f"未知白名单根目录：{root_kind}")
    base = roots[root_kind]

    cleaned_parts: list[str] = []
    for raw in parts:
        seg = str(raw or "").strip()
        if not seg:
            raise GuardViolation("路径段不能为空")
        if seg.startswith(("/", "\\")) or ":" in seg:
            raise GuardViolation(f"禁止绝对路径或盘符参数：{seg}")
        norm = seg.replace("\\", "/")
        for sub in norm.split("/"):
            if sub in ("", ".", ".."):
                raise GuardViolation(f"检测到目录穿越或非法路径段：{seg}")
            if _FORBIDDEN_NAME_RE.search(sub):
                raise GuardViolation(f"禁止访问敏感文件或目录：{sub}")
            cleaned_parts.append(sub)

    candidate = base.joinpath(*cleaned_parts)
    # 先校验未解引用的词法路径，再校验 resolve() 后的真实物理路径防 symlink 逃逸
    try:
        resolved = candidate.resolve(strict=False)
    except OSError as exc:
        raise GuardViolation(f"路径解析失败：{exc}") from exc

    try:
        resolved.relative_to(base)
    except ValueError as exc:
        raise GuardViolation(f"路径越出白名单根目录 {root_kind}：{resolved}") from exc

    if candidate.is_symlink():
        target = candidate.resolve(strict=False)
        try:
            target.relative_to(base)
        except ValueError as exc:
            raise GuardViolation(f"禁止符号链接逃逸白名单目录：{candidate.name}") from exc

    if must_exist and not resolved.exists():
        raise GuardViolation(f"目标路径不存在：{resolved.name}", error_code="NOT_FOUND")
    return resolved


def validate_ops_slug(slug: str) -> str:
    clean = (slug or "").strip()
    if not _SAFE_SLUG_RE.match(clean):
        raise GuardViolation(f"非法标识格式：{slug}", error_code="INVALID_ARGUMENT")
    return clean


def validate_user_id(user_id: int) -> int:
    try:
        uid = int(user_id)
    except (TypeError, ValueError) as exc:
        raise GuardViolation(f"非法 user_id：{user_id}", error_code="INVALID_ARGUMENT") from exc
    if uid <= 0:
        raise GuardViolation(f"user_id 必须为正整数：{uid}", error_code="INVALID_ARGUMENT")
    return uid


def assert_safe_readonly_sql(sql: str) -> str:
    """只读 SQL 词法硬校验：仅允许单条 SELECT，禁止 DDL/DML/注释/password 列。"""
    stripped = (sql or "").strip()
    if not stripped:
        raise GuardViolation("SQL 不能为空")
    if not stripped.upper().startswith("SELECT "):
        raise GuardViolation("仅允许 SELECT 只读查询")
    if _FORBIDDEN_SQL_RE.search(stripped):
        raise GuardViolation("检测到禁止的 SQL 关键字、注释或多语句分隔符")
    if _PASSWORD_COL_RE.search(stripped):
        raise GuardViolation("禁止查询 password 敏感列")
    return stripped


def clamp_rows(limit: int, *, default: int = 50) -> int:
    try:
        val = int(limit)
    except (TypeError, ValueError):
        val = default
    return max(1, min(val, MAX_QUERY_ROWS))


__all__ = [
    "GuardViolation",
    "MAX_QUERY_ROWS",
    "allowed_roots",
    "safe_ops_path",
    "validate_ops_slug",
    "validate_user_id",
    "assert_safe_readonly_sql",
    "clamp_rows",
]
