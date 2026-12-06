"""管理员（ADMIN）专属运营分析工具（普通用户物理不可见）。"""

import asyncio
from typing import Any

from ..auth import UserIdentity
from ..gateway_client import GatewayClient, gateway_client


async def admin_audit_overview(
    identity: UserIdentity,
    low_stock_threshold: int = 10,
    gw: GatewayClient | None = None,
) -> dict[str, Any]:
    """L0 读：仅 ADMIN 可调用，巡检高时长疑似刷分记录、低库存商品与优惠券核销情况。"""
    if not identity.is_admin:
        return {"error": "无管理员权限"}

    client = gw or gateway_client
    records_res, products_res, coupons_res = await asyncio.gather(
        client.get("/api/admin/records/page", identity.token, params={"pageNo": 1, "pageSize": 50}),
        client.get("/api/admin/products/page", identity.token, params={"pageNo": 1, "pageSize": 50}),
        client.get("/api/admin/coupons/list", identity.token),
        return_exceptions=True,
    )

    records = (records_res.get("list") if isinstance(records_res, dict) else []) or []
    products = (products_res.get("list") if isinstance(products_res, dict) else []) or []
    coupons = coupons_res if isinstance(coupons_res, list) else []

    # 筛选单次超过 4 小时（14400 秒）的高时长打卡记录供运营核查
    high_duration = [
        {
            "recordId": r.get("id"),
            "userId": r.get("userId"),
            "sportName": r.get("sportName"),
            "minutes": round(int(r.get("duration") or 0) / 60, 1),
            "submitTime": r.get("submitTime"),
        }
        for r in records
        if isinstance(r, dict) and int(r.get("duration") or 0) >= 14400
    ]

    low_stock = [
        {
            "productId": p.get("id"),
            "name": p.get("name"),
            "stock": p.get("stock"),
            "sold": p.get("sold"),
            "status": p.get("status"),
        }
        for p in products
        if isinstance(p, dict) and int(p.get("stock") or 0) <= int(low_stock_threshold)
    ]

    return {
        "sampledRecords": len(records),
        "suspiciousLongRecords": high_duration[:15],
        "lowStockProducts": low_stock[:15],
        "couponSummary": [
            {
                "id": c.get("id"),
                "name": c.get("name"),
                "status": c.get("status"),
                "totalNum": c.get("totalNum"),
                "issueNum": c.get("issueNum"),
            }
            for c in coupons[:15]
            if isinstance(c, dict)
        ],
    }
