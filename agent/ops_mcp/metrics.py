"""只读业务指标模板引擎（基于 docs/sql/yuedong-schema.sql 权威 DDL）。

安全红线：
- 只接受命名指标模板 + 参数化时间窗（days），严禁模型拼接任意 SQL；
- 每次查询前执行 assert_safe_readonly_sql 词法守门 + 会话级 SET SESSION TRANSACTION READ ONLY；
- 只输出聚合数字，不输出 yd_user 明细列、不输出 order_no / request_id；
- 延迟导入 pymysql（防止 MCP stdio 探测启动加载重依赖），支持注入 executor 便于单测与离线 fixture。
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable

from .guard import GuardViolation, assert_safe_readonly_sql
from .store import err, ok


@dataclass(frozen=True)
class MetricTemplate:
    name: str
    description: str
    sql: str
    uses_since: bool = True


METRIC_TEMPLATES: dict[str, MetricTemplate] = {
    "active_users": MetricTemplate(
        name="active_users",
        description="时间窗内有运动打卡记录的去重活跃用户数",
        sql=(
            "SELECT COUNT(DISTINCT user_id) AS active_users, COUNT(*) AS sport_records "
            "FROM yuedong_sport.sport_record WHERE create_time >= %s"
        ),
    ),
    "checkin_count": MetricTemplate(
        name="checkin_count",
        description="时间窗内每日签到总次数与去重签到用户数",
        sql=(
            "SELECT COUNT(*) AS checkin_count, COUNT(DISTINCT user_id) AS checkin_users "
            "FROM yuedong_points.sport_sign_record WHERE create_time >= %s"
        ),
    ),
    "points_issued": MetricTemplate(
        name="points_issued",
        description="时间窗内正向发放积分、扣回积分与净发放积分",
        sql=(
            "SELECT "
            "COALESCE(SUM(CASE WHEN points > 0 THEN points ELSE 0 END), 0) AS gross_points, "
            "COALESCE(SUM(CASE WHEN points < 0 THEN points ELSE 0 END), 0) AS reversed_points, "
            "COALESCE(SUM(points), 0) AS net_points, "
            "COUNT(*) AS ledger_rows "
            "FROM yuedong_points.sport_points_record WHERE create_time >= %s"
        ),
    ),
    "order_paid": MetricTemplate(
        name="order_paid",
        description="时间窗内已支付/已完成订单数与实付总额（分）",
        sql=(
            "SELECT COUNT(*) AS paid_orders, COALESCE(SUM(pay_amount), 0) AS paid_amount_fen "
            "FROM yuedong_product.sport_order WHERE status IN (1, 3) AND create_time >= %s"
        ),
    ),
    "seckill_sold": MetricTemplate(
        name="seckill_sold",
        description="秒杀库存池汇总（总库存、剩余库存、已扣减数与已生成秒杀订单数）",
        sql=(
            "SELECT "
            "COUNT(*) AS active_campaigns, "
            "COALESCE(SUM(total_stock), 0) AS total_stock, "
            "COALESCE(SUM(available_stock), 0) AS available_stock, "
            "COALESCE(SUM(total_stock - available_stock), 0) AS deducted_stock "
            "FROM yuedong_product.seckill_product"
        ),
        uses_since=False,
    ),
    "coupon_issued": MetricTemplate(
        name="coupon_issued",
        description="时间窗内已发放用户优惠券数与已核销数",
        sql=(
            "SELECT COUNT(*) AS issued_coupons, "
            "COALESCE(SUM(CASE WHEN status = 2 THEN 1 ELSE 0 END), 0) AS used_coupons "
            "FROM yuedong_product.user_coupon WHERE create_time >= %s"
        ),
    ),
    "outbox_backlog": MetricTemplate(
        name="outbox_backlog",
        description="事务发件箱 mq_outbox 待发(0)/发送中(3)/失败(2)积压量",
        sql=(
            "SELECT "
            "COALESCE(SUM(CASE WHEN status = 0 THEN 1 ELSE 0 END), 0) AS pending_count, "
            "COALESCE(SUM(CASE WHEN status = 3 THEN 1 ELSE 0 END), 0) AS claiming_count, "
            "COALESCE(SUM(CASE WHEN status = 2 THEN 1 ELSE 0 END), 0) AS failed_count, "
            "COALESCE(SUM(CASE WHEN status IN (0, 2, 3) THEN 1 ELSE 0 END), 0) AS total_backlog "
            "FROM yuedong_sport.mq_outbox"
        ),
        uses_since=False,
    ),
    "purchase_orphan": MetricTemplate(
        name="purchase_orphan",
        description="purchase_request 孤儿/脏状态预扣记录数（PENDING/FAILED 或 dirty=1）",
        sql=(
            "SELECT "
            "COALESCE(SUM(CASE WHEN state = 'PENDING' THEN 1 ELSE 0 END), 0) AS pending_count, "
            "COALESCE(SUM(CASE WHEN state = 'FAILED' THEN 1 ELSE 0 END), 0) AS failed_count, "
            "COALESCE(SUM(CASE WHEN dirty = 1 THEN 1 ELSE 0 END), 0) AS dirty_count, "
            "COUNT(*) AS orphan_total "
            "FROM yuedong_product.purchase_request "
            "WHERE state IN ('PENDING', 'FAILED') OR dirty = 1"
        ),
        uses_since=False,
    ),
    "board_refresh_backlog": MetricTemplate(
        name="board_refresh_backlog",
        description="榜单增量刷新表 board_refresh 待刷新积压行数",
        sql="SELECT COUNT(*) AS backlog_count FROM yuedong_points.board_refresh",
        uses_since=False,
    ),
}

QueryExecutor = Callable[[str, tuple[Any, ...]], list[dict[str, Any]]]


def _mysql_executor(sql: str, params: tuple[Any, ...]) -> list[dict[str, Any]]:
    import pymysql  # 懒加载，避免 MCP stdio 探测启动慢

    host = os.environ.get("YUEDONG_RO_HOST", "127.0.0.1")
    port = int(os.environ.get("YUEDONG_RO_PORT", "3306"))
    user = os.environ.get("YUEDONG_RO_USER", "yuedong_ro")
    password = os.environ.get("YUEDONG_RO_PASSWORD", "")
    timeout = float(os.environ.get("YUEDONG_RO_TIMEOUT", "5"))

    conn = pymysql.connect(
        host=host,
        port=port,
        user=user,
        password=password,
        charset="utf8mb4",
        connect_timeout=timeout,
        read_timeout=timeout,
        write_timeout=timeout,
        cursorclass=pymysql.cursors.DictCursor,
        autocommit=True,
    )
    try:
        with conn.cursor() as cur:
            cur.execute("SET SESSION TRANSACTION READ ONLY")
            cur.execute("SET SESSION MAX_EXECUTION_TIME = 5000")
            cur.execute(sql, params)
            rows = cur.fetchall()
            return [dict(r) for r in (rows or [])[:200]]
    finally:
        conn.close()


def run_business_metric(
    metric: str,
    *,
    days: int = 7,
    executor: QueryExecutor | None = None,
) -> dict[str, Any]:
    """执行单个命名只读聚合指标模板，返回统一证据外壳。"""
    key = (metric or "").strip()
    if key not in METRIC_TEMPLATES:
        return err(
            "INVALID_ARGUMENT",
            f"未知指标模板：{metric}，仅允许白名单模板：{sorted(METRIC_TEMPLATES)}",
        )
    tpl = METRIC_TEMPLATES[key]
    try:
        safe_sql = assert_safe_readonly_sql(tpl.sql)
    except GuardViolation as exc:
        return err(exc.error_code, str(exc))

    days_clamped = max(1, min(int(days or 7), 90))
    since_dt = (datetime.now() - timedelta(days=days_clamped)).strftime("%Y-%m-%d %H:%M:%S")
    params: tuple[Any, ...] = (since_dt,) if tpl.uses_since else ()
    window = f"last_{days_clamped}d" if tpl.uses_since else "current"

    fixture_path = (os.environ.get("YUEDONG_PLATFORM_FIXTURE") or "").strip()
    if executor is None and fixture_path:
        try:
            fixture_doc = json.loads(Path(fixture_path).read_text(encoding="utf-8"))
            if isinstance(fixture_doc, dict) and key in fixture_doc:
                rows = [dict(fixture_doc[key])]
            else:
                rows = [{}]
        except (OSError, ValueError) as exc:
            return err("DB_UNAVAILABLE", f"读取平台 fixture 失败：{exc}")
    else:
        exec_fn = executor or _mysql_executor
        try:
            rows = exec_fn(safe_sql, params)
        except ImportError:
            return err(
                "DEPENDENCY_MISSING",
                "缺少可选依赖 pymysql（请执行 uv sync --extra ops 安装）",
            )
        except Exception as exc:  # noqa: BLE001
            return err("DB_UNAVAILABLE", f"只读数据库查询失败（请确认 MySQL 与 yuedong_ro 已就绪）：{exc}")

    row = rows[0] if rows else {}
    # 转为纯 JSON 标量（Decimal -> int/float）
    clean_row: dict[str, Any] = {}
    for col, val in row.items():
        if hasattr(val, "__float__") and not isinstance(val, (int, float, bool)):
            clean_row[col] = int(val) if float(val).is_integer() else round(float(val), 4)
        else:
            clean_row[col] = val

    primary_val = next(iter(clean_row.values()), None)
    return ok(
        {
            "metric": key,
            "description": tpl.description,
            "window": window,
            "values": clean_row,
            "readonly_enforced": True,
        },
        evidence=[{"type": "metric", "id": key, "window": window, "value": primary_val}],
        masked=["username", "nickname", "avatar", "password"],
        hint="只读聚合模板结果，可直接以 metric:<name>@<window> 引用",
    )


__all__ = ["METRIC_TEMPLATES", "MetricTemplate", "run_business_metric"]
