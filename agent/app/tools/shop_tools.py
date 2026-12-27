"""商城装备导购、秒杀比价与最优优惠券精算工具（按需挂载）。"""

import asyncio
from datetime import datetime
from typing import Any

from ..actions.ticket_store import create_ticket
from ..auth import UserIdentity
from ..gateway_client import GatewayClient, gateway_client


def _active(row: dict, begin: str, end: str) -> bool:
    now = datetime.now()
    try:
        return (not row.get(begin) or datetime.fromisoformat(row[begin]) <= now) and (
            not row.get(end) or datetime.fromisoformat(row[end]) >= now)
    except (TypeError, ValueError):
        return False


def _fmt_yuan(fen: int) -> str:
    return f"¥{fen / 100:.2f}"


def calculate_coupon_discount(discount_type: int, discount_value: int, total_fen: int) -> int:
    """复刻 Java CouponService.calculateDiscount 精确算法（单位：分）。

    discount_type == 1：无门槛立减 discount_value 分；
    discount_type == 2：折扣率（如 80 表示 8 折），减免 total * (100 - value) // 100。
    """
    if total_fen <= 0:
        return 0
    if discount_type == 1:
        return max(0, min(total_fen, int(discount_value)))
    if discount_type == 2:
        rate = max(0, min(100, int(discount_value)))
        return max(0, min(total_fen, total_fen * (100 - rate) // 100))
    return 0


async def search_gear_and_deals(
    identity: UserIdentity,
    keyword: str | None = None,
    category_id: int | None = None,
    gw: GatewayClient | None = None,
) -> dict[str, Any]:
    """L0 读：并发搜索上架运动商品并关联当前进行中的秒杀活动。"""
    client = gw or gateway_client
    params: dict[str, Any] = {"pageNo": 1, "pageSize": 10}
    if keyword:
        params["keyword"] = keyword.strip()
    if category_id:
        params["categoryId"] = int(category_id)

    products_res, seckill_res = await asyncio.gather(
        client.get("/api/products/page", identity.token, params=params),
        client.get("/api/seckill/list", identity.token),
        return_exceptions=True,
    )

    products = (
        products_res.get("list") if isinstance(products_res, dict) else []
    ) or []
    seckills = seckill_res if isinstance(seckill_res, list) else []
    seckill_by_pid = {
        int(s["productId"]): s
        for s in seckills
        if isinstance(s, dict) and s.get("productId") is not None and _active(s, "startTime", "endTime")
    }

    items: list[dict[str, Any]] = []
    for p in products:
        if not isinstance(p, dict):
            continue
        pid = int(p.get("id") or 0)
        price_fen = int(p.get("price") or 0)
        sk = seckill_by_pid.get(pid)
        entry: dict[str, Any] = {
            "productId": pid,
            "name": p.get("name"),
            "categoryName": p.get("categoryName"),
            "priceFen": price_fen,
            "priceYuan": _fmt_yuan(price_fen),
            "stock": p.get("stock"),
            "sold": p.get("sold"),
        }
        if sk:
            sk_fen = int(sk.get("seckillPrice") or 0)
            entry["seckill"] = {
                "seckillId": sk.get("id"),
                "seckillPriceFen": sk_fen,
                "seckillPriceYuan": _fmt_yuan(sk_fen),
                "availableStock": sk.get("availableStock"),
                "perUserLimit": sk.get("perUserLimit"),
                "myBought": sk.get("myBought") or 0,
            }
        items.append(entry)

    return {
        "products": items,
        "activeSeckillCount": len(seckills),
    }


async def calc_best_deal(
    identity: UserIdentity,
    product_id: int,
    quantity: int = 1,
    gw: GatewayClient | None = None,
) -> dict[str, Any]:
    """L0 聚合精算工具：对比商品原价、秒杀价、已领未使用券与领券中心可领券，精确算出最低实付。"""
    client = gw or gateway_client
    qty = max(1, min(int(quantity or 1), 20))

    detail_res, my_coupons_res, avail_coupons_res, seckill_res = await asyncio.gather(
        client.get(f"/api/products/{int(product_id)}", identity.token),
        client.get("/api/user-coupons/page", identity.token, params={"pageNo": 1, "pageSize": 50, "status": 1}),
        client.get("/api/user-coupons/available", identity.token),
        client.get("/api/seckill/list", identity.token),
        return_exceptions=True,
    )

    if isinstance(detail_res, Exception) or not isinstance(detail_res, dict):
        return {"error": f"商品 #{product_id} 查询失败或已下架"}

    unit_fen = int(detail_res.get("price") or 0)
    total_fen = unit_fen * qty
    my_coupons = (my_coupons_res.get("list") if isinstance(my_coupons_res, dict) else []) or []
    avail_coupons = avail_coupons_res if isinstance(avail_coupons_res, list) else []
    seckills = seckill_res if isinstance(seckill_res, list) else []

    options: list[dict[str, Any]] = [
        {
            "strategy": "normal_no_coupon",
            "label": "原价直接购买",
            "payFen": total_fen,
            "payYuan": _fmt_yuan(total_fen),
            "discountFen": 0,
            "discountYuan": _fmt_yuan(0),
        }
    ]

    # 1. 评估秒杀价（若存在且有库存未超限购）
    for sk in seckills:
        if not isinstance(sk, dict) or int(sk.get("productId") or 0) != int(product_id):
            continue
        avail_stock = int(sk.get("availableStock") or 0)
        limit = int(sk.get("perUserLimit") or 1)
        bought = int(sk.get("myBought") or 0)
        if _active(sk, "startTime", "endTime") and avail_stock >= qty and (bought + qty) <= limit:
            sk_total = int(sk.get("seckillPrice") or 0) * qty
            options.append({
                "strategy": "seckill",
                "label": f"参与限时秒杀（秒杀价 {_fmt_yuan(int(sk.get('seckillPrice') or 0))}/件）",
                "seckillId": sk.get("id"),
                "payFen": sk_total,
                "payYuan": _fmt_yuan(sk_total),
                "discountFen": max(0, total_fen - sk_total),
                "discountYuan": _fmt_yuan(max(0, total_fen - sk_total)),
            })

    # 2. 评估用户已领未使用券
    for uc in my_coupons:
        if not isinstance(uc, dict) or uc.get("status") != 1 or not _active(uc, "termBeginTime", "termEndTime"):
            continue
        disc = calculate_coupon_discount(
            int(uc.get("discountType") or 0),
            int(uc.get("discountValue") or 0),
            total_fen,
        )
        pay = max(0, total_fen - disc)
        options.append({
            "strategy": "use_owned_coupon",
            "label": f"使用已领券「{uc.get('name')}」",
            "userCouponId": uc.get("id"),
            "couponName": uc.get("name"),
            "payFen": pay,
            "payYuan": _fmt_yuan(pay),
            "discountFen": disc,
            "discountYuan": _fmt_yuan(disc),
        })

    # 3. 评估领券中心尚未领取的可领券
    for c in avail_coupons:
        if not isinstance(c, dict) or not c.get("canReceive", c.get("available") and not c.get("received")):
            continue
        if not c.get("canUseNow", True):
            continue
        disc = calculate_coupon_discount(
            int(c.get("discountType") or 0),
            int(c.get("discountValue") or 0),
            total_fen,
        )
        pay = max(0, total_fen - disc)
        options.append({
            "strategy": "receive_and_use_coupon",
            "label": f"先去领券中心领「{c.get('name')}」再下单",
            "receiveCouponId": c.get("id"),
            "couponName": c.get("name"),
            "payFen": pay,
            "payYuan": _fmt_yuan(pay),
            "discountFen": disc,
            "discountYuan": _fmt_yuan(disc),
        })

    options.sort(key=lambda o: o["payFen"])
    return {
        "productId": int(product_id),
        "productName": detail_res.get("name"),
        "quantity": qty,
        "originalTotalFen": total_fen,
        "originalTotalYuan": _fmt_yuan(total_fen),
        "stock": detail_res.get("stock"),
        "bestOption": options[0],
        "allOptions": options[:5],
    }


async def get_my_orders_and_coupons(
    identity: UserIdentity,
    gw: GatewayClient | None = None,
) -> dict[str, Any]:
    """L0 读：一次查看我的订单（尤其待支付）与我的未使用优惠券。"""
    client = gw or gateway_client
    orders_res, coupons_res = await asyncio.gather(
        client.get("/api/orders/page", identity.token, params={"pageNo": 1, "pageSize": 10}),
        client.get("/api/user-coupons/page", identity.token, params={"pageNo": 1, "pageSize": 20, "status": 1}),
        return_exceptions=True,
    )
    orders = (orders_res.get("list") if isinstance(orders_res, dict) else []) or []
    coupons = (coupons_res.get("list") if isinstance(coupons_res, dict) else []) or []
    return {
        "orders": [
            {
                "orderId": o.get("id"),
                "orderNo": o.get("orderNo"),
                "status": o.get("status"),
                "payYuan": _fmt_yuan(int(o.get("payAmount") or 0)),
                "createTime": o.get("createTime"),
                "items": o.get("items") or [],
            }
            for o in orders
            if isinstance(o, dict)
        ],
        "unusedCoupons": [
            {
                "userCouponId": c.get("id"),
                "name": c.get("name"),
                "discountType": c.get("discountType"),
                "discountValue": c.get("discountValue"),
                "termEndTime": c.get("termEndTime"),
            }
            for c in coupons
            if isinstance(c, dict)
        ],
    }


async def propose_shop_action(
    identity: UserIdentity,
    *,
    action: str,
    product_id: int | None = None,
    product_name: str = "",
    quantity: int = 1,
    coupon_id: int | None = None,
    user_coupon_id: int | None = None,
    seckill_id: int | None = None,
    order_id: int | None = None,
    estimated_pay_yuan: str = "",
    gw: GatewayClient | None = None,
    conv_id: str | None = None,
    task_id: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """L2 敏感写：签发领券 / 下单 / 秒杀 / 模拟支付 / 取消订单确认卡。"""
    act = (action or "").strip().lower()
    client = gw or gateway_client
    task_meta: dict[str, Any] = {}
    if conv_id and task_id:
        task_meta = {"_convId": str(conv_id), "_taskId": str(task_id)}

    if act == "receive_coupon":
        if not coupon_id:
            return {"error": "领券必须提供 coupon_id"}, None
        card = await create_ticket(
            identity.user_id,
            action_type="coupon_receive",
            title="确认领取优惠券",
            summary=f"领取优惠券 #{coupon_id}",
            details=[{"label": "券模板 ID", "value": str(coupon_id)}],
            payload={"couponId": int(coupon_id)},
        )
        return {"ticketCreated": True, "card": card}, card

    if act == "create_order":
        if not product_id:
            return {"error": "下单必须提供 product_id"}, None
        qty = max(1, int(quantity or 1))
        # 下单签发确认卡前必须实时复查商品价格与库存，绝不轻信 task_state 快照
        try:
            live_product = await client.get(f"/api/products/{int(product_id)}", identity.token)
        except Exception as exc:  # noqa: BLE001
            return {"error": f"实时核验商品 #{product_id} 失败，请稍后重试：{exc}"}, None
        if not isinstance(live_product, dict) or not live_product.get("id"):
            return {"error": f"商品 #{product_id} 已下架或不存在，请重新搜索商品"}, None

        live_name = str(live_product.get("name") or product_name or f"商品 #{product_id}").strip()
        raw_stock = live_product.get("stock")
        if isinstance(raw_stock, (int, float)) and not isinstance(raw_stock, bool) and int(raw_stock) < qty:
            return {
                "error": f"商品「{live_name}」当前库存不足（剩余 {int(raw_stock)} 件，需要 {qty} 件），暂无法下单"
            }, None

        live_unit_fen = int(live_product.get("price") or 0)
        live_total_fen = live_unit_fen * qty
        live_total_yuan = _fmt_yuan(live_total_fen) if live_unit_fen > 0 else ""

        details = [
            {"label": "商品", "value": live_name},
            {"label": "数量", "value": f"{qty} 件"},
        ]
        if live_total_yuan:
            details.append({"label": "实时原价", "value": live_total_yuan})
        if user_coupon_id:
            details.append({"label": "使用优惠券", "value": f"用户券 #{user_coupon_id}"})
        elif coupon_id:
            details.append({"label": "自动先领券再用", "value": f"领券中心 #{coupon_id}"})

        if user_coupon_id or coupon_id:
            pay_display = estimated_pay_yuan or live_total_yuan
            if pay_display:
                details.append({"label": "预计实付", "value": f"{pay_display}（以实时结算为准）"})
        else:
            pay_display = live_total_yuan or estimated_pay_yuan
            if pay_display:
                details.append({"label": "实时实付", "value": pay_display})

        card = await create_ticket(
            identity.user_id,
            action_type="order_create",
            title="确认创建装备订单",
            summary=f"{live_name} × {qty}"
            + (f"（预计实付 {pay_display}）" if pay_display else ""),
            warning="下单将锁定库存并核销所选优惠券，待支付订单 30 分钟内未支付将自动关闭。",
            details=details,
            payload={
                "productId": int(product_id),
                "quantity": qty,
                "userCouponId": int(user_coupon_id) if user_coupon_id else None,
                "receiveCouponId": int(coupon_id) if coupon_id else None,
                **task_meta,
            },
        )
        return {"ticketCreated": True, "card": card}, card

    if act == "seckill":
        if not seckill_id:
            return {"error": "秒杀必须提供 seckill_id"}, None
        qty = max(1, int(quantity or 1))
        card = await create_ticket(
            identity.user_id,
            action_type="seckill_order",
            title="确认参与限时秒杀",
            summary=f"秒杀抢购：{product_name or f'活动 #{seckill_id}'} × {qty}",
            warning="秒杀名额有限，点击确认后立即提交异步排队抢购。",
            details=[
                {"label": "秒杀活动 ID", "value": str(seckill_id)},
                {"label": "数量", "value": str(qty)},
            ],
            payload={"seckillId": int(seckill_id), "quantity": qty, **task_meta},
        )
        return {"ticketCreated": True, "card": card}, card

    if act in ("pay_order", "cancel_order"):
        if not order_id:
            return {"error": "操作订单必须提供 order_id"}, None
        is_pay = act == "pay_order"
        card = await create_ticket(
            identity.user_id,
            action_type="order_pay" if is_pay else "order_cancel",
            title="确认模拟支付订单" if is_pay else "确认取消订单",
            summary=f"{'模拟支付' if is_pay else '取消'}订单 #{order_id}",
            warning="本平台使用模拟支付，不产生真实扣款。" if is_pay else "取消后将自动回补库存并退还优惠券。",
            details=[{"label": "订单 ID", "value": str(order_id)}],
            payload={"orderId": int(order_id)},
        )
        return {"ticketCreated": True, "card": card}, card

    return {"error": f"未知商城动作：{action}"}, None
