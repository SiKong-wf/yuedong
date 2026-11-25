#!/usr/bin/env bash
# 冒烟测试：串行走通「登录 -> 权限 -> 我的运动/运动记录 -> 积分/签到 -> 优惠券/下单/支付 -> 后台查询」主链路
# 用法：bash scripts/smoke-test.sh [网关地址]，默认 http://127.0.0.1:8080
# 前置条件：
#   1. MySQL/Redis/RabbitMQ/Nacos 已启动，且已导入 docs/sql 下的建表与种子数据
#   2. 四个业务服务与网关均已启动并注册到 Nacos
#   3. 存在种子账号 user/user123、admin/admin123，商品 1001 存在
# 任一断言失败即退出（exit 1），适合放在部署后自动执行
set -euo pipefail

BASE="${1:-http://127.0.0.1:8080}"
# 时间戳用于生成幂等号，避免重复执行时撞唯一键
TS="$(date +%s)"
PASS=0

say() { printf '\n[%s] %s\n' "$1" "$2"; }
ok() { PASS=$((PASS + 1)); printf '  OK  %s\n' "$1"; }
fail() { printf '  FAIL %s\n' "$1"; exit 1; }

# 从标准输入解析 JSON，参数为 Python 取值表达式（如 ['data']['token']）
json_get() {
  python -c "import sys,json; d=json.load(sys.stdin); print(eval('d'+sys.argv[1]))" "$1"
}

# 1. 普通用户登录，后续接口均携带该 token
say 1 "login user"
LOGIN=$(curl -fsS -X POST "$BASE/api/auth/login" \
  -H 'Content-Type: application/json' \
  -d '{"username":"user","password":"user123"}')
TOKEN=$(printf '%s' "$LOGIN" | json_get "['data']['token']")
[ -n "$TOKEN" ] || fail "empty token"
ok "user login"

# 2. 管理员可访问 /api/admin/**；普通用户访问同一接口必须被网关/服务拦截为 403
say 2 "login admin and role guard"
ADMIN_LOGIN=$(curl -fsS -X POST "$BASE/api/auth/login" \
  -H 'Content-Type: application/json' \
  -d '{"username":"admin","password":"admin123"}')
ADMIN_TOKEN=$(printf '%s' "$ADMIN_LOGIN" | json_get "['data']['token']")
ADMIN_RECORDS=$(curl -fsS "$BASE/api/admin/records/page?pageNo=1&pageSize=1" -H "Authorization: Bearer $ADMIN_TOKEN")
printf '%s' "$ADMIN_RECORDS" | grep -q '"code":200' || fail "admin records"
USER_ADMIN_STATUS=$(curl -s -o /dev/null -w '%{http_code}' "$BASE/api/admin/records/page?pageNo=1&pageSize=1" \
  -H "Authorization: Bearer $TOKEN")
[ "$USER_ADMIN_STATUS" = "403" ] || fail "expected 403, got $USER_ADMIN_STATUS"
ok "admin works, normal user gets 403"

# 3. 先创建“我的运动”，再提交一条 30 分钟运动记录，随后等待 MQ 异步计分落库
say 3 "create my sport and record"
SPORT_ID=$(curl -fsS -X POST "$BASE/api/sport/my-types" \
  -H 'Content-Type: application/json' \
  -H "Authorization: Bearer $TOKEN" \
  -d "{\"name\":\"冒烟运动$TS\",\"icon\":\"🏃\"}" | json_get "['data']")
RECORD=$(curl -fsS -X POST "$BASE/api/sport/records" \
  -H 'Content-Type: application/json' \
  -H "Authorization: Bearer $TOKEN" \
  -d "{\"userSportId\":$SPORT_ID,\"duration\":1800}")
printf '%s' "$RECORD" | grep -q '"code":200' || fail "create record"
# sleep 4：给 RabbitMQ 消费与积分入账留出时间，查看 today 时已包含本条运动积分
sleep 4
ok "record created and MQ wait"

# 4. 查询今日积分并签到；40005 表示今日已签到，视为通过（脚本可重复执行）
say 4 "points and sign-in"
TODAY=$(curl -fsS "$BASE/api/points/today" -H "Authorization: Bearer $TOKEN")
printf '%s' "$TODAY" | grep -q '"code":200' || fail "points today"
SIGN=$(curl -sS -X POST "$BASE/api/sign-records" -H "Authorization: Bearer $TOKEN")
printf '%s' "$SIGN" | grep -q '"code":200' || printf '%s' "$SIGN" | grep -q '"code":40005' || fail "sign"
ok "points and sign-in"

# 5. 领券并下单支付：先挑一张未领取且可用的券，领不到则无券下单
# requestId 同样使用时间戳幂等，避免重复下单
say 5 "coupon and order"
COUPON_ID=$(curl -fsS "$BASE/api/user-coupons/available" -H "Authorization: Bearer $TOKEN" \
  | python -c "import sys,json; d=json.load(sys.stdin)['data']; print(next((c['id'] for c in d if not c.get('received') and c.get('available')), ''))" 2>/dev/null || true)
COUPON_JSON=""
if [ -n "$COUPON_ID" ]; then
  RECEIVE=$(curl -fsS -X POST "$BASE/api/user-coupons/$COUPON_ID/receive" -H "Authorization: Bearer $TOKEN")
  USER_COUPON_ID=$(printf '%s' "$RECEIVE" | json_get "['data']['userCouponId']")
  COUPON_JSON=",\"userCouponId\":$USER_COUPON_ID"
fi
ORDER=$(curl -fsS -X POST "$BASE/api/orders" \
  -H 'Content-Type: application/json' \
  -H "Authorization: Bearer $TOKEN" \
  -d "{\"productId\":1001,\"quantity\":1,\"requestId\":\"smoke-order-$TS\"$COUPON_JSON}")
printf '%s' "$ORDER" | grep -q '"code":200' || fail "create order"
ORDER_ID=$(printf '%s' "$ORDER" | json_get "['data']['id']")
PAY=$(curl -fsS -X POST "$BASE/api/orders/$ORDER_ID/pay" -H "Authorization: Bearer $TOKEN")
printf '%s' "$PAY" | grep -q '"code":200' || fail "pay order"
ok "coupon/order/payment"

# 6. 后台分页查询运动记录，验证管理员数据权限与分页参数
say 6 "admin records"
ADMIN_RECORDS=$(curl -fsS "$BASE/api/admin/records/page?pageNo=1&pageSize=5" -H "Authorization: Bearer $ADMIN_TOKEN")
printf '%s' "$ADMIN_RECORDS" | grep -q '"code":200' || fail "admin records"
ok "admin records"

# 输出累计通过项数量；脚本未中断即代表全链路成功
printf '\nPASS: %s checks\n' "$PASS"
