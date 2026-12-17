#!/usr/bin/env bash
# 冒烟测试：串行走通「登录 -> 权限 -> 我的运动/运动记录 -> 积分/签到 -> 优惠券/下单/支付 -> 后台查询」主链路
# 用法：bash scripts/smoke-test.sh [网关地址]，默认 http://127.0.0.1:8080
# 前置条件：
#   1. MySQL/Redis/RabbitMQ/Nacos 已启动，且已导入 docs/sql 下的建表与种子数据
#   2. 四个业务服务与网关均已启动并注册到 Nacos
#   3. 存在种子账号 user/user123、admin/admin123，商品 1001 存在
# 仅在隔离的测试环境运行，会创建运动流水并模拟支付。日内重复执行复用同一组请求。
set -euo pipefail

BASE="${1:-http://127.0.0.1:8080}"
# 相同测试环境同一天只产生一笔订单，跨日采用业务时区。
TS="$(TZ=Asia/Shanghai date +%Y%m%d)"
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
SPORT_ID=$(curl -fsS "$BASE/api/sport/my-types" -H "Authorization: Bearer $TOKEN" \
  | python -c "import sys,json; print(next((r['id'] for r in json.load(sys.stdin)['data'] if r['name']=='冒烟运动'),''))")
if [ -z "$SPORT_ID" ]; then
  SPORT_ID=$(curl -fsS -X POST "$BASE/api/sport/my-types" -H 'Content-Type: application/json' \
    -H "Authorization: Bearer $TOKEN" -d '{"name":"冒烟运动","icon":"🏃"}' | json_get "['data']")
fi
RECORD_ID=$(curl -fsS -X POST "$BASE/api/sport/records" \
  -H 'Content-Type: application/json' -H "Authorization: Bearer $TOKEN" \
  -d "{\"userSportId\":$SPORT_ID,\"duration\":1800,\"requestId\":\"smoke-record-$TS\"}" \
  | json_get "['data']")
[[ "$RECORD_ID" =~ ^[0-9]+$ ]] || fail "invalid record ID"
for ((i=0; i<40; i++)); do
  POINTS=$(curl -fsS "$BASE/api/points/records/sport-points?recordIds=$RECORD_ID" -H "Authorization: Bearer $TOKEN" \
    | python -c "import sys,json; print(next((r['points'] for r in json.load(sys.stdin)['data'] if str(r['recordId'])==sys.argv[1]),''))" "$RECORD_ID")
  [ -n "$POINTS" ] && break
  sleep 0.5
done
[ "$POINTS" = "3" ] || fail "record $RECORD_ID expected 3 points, got $POINTS"
ok "record $RECORD_ID credited 3 points"

# 4. 查询今日积分并签到；40005 表示今日已签到，视为通过（脚本可重复执行）
say 4 "points and sign-in"
TODAY=$(curl -fsS "$BASE/api/points/today" -H "Authorization: Bearer $TOKEN")
printf '%s' "$TODAY" | grep -q '"code":200' || fail "points today"
SIGN=$(curl -sS -X POST "$BASE/api/sign-records" -H "Authorization: Bearer $TOKEN")
printf '%s' "$SIGN" | grep -q '"code":200' || printf '%s' "$SIGN" | grep -q '"code":40005' || fail "sign"
ok "points and sign-in"

# 5. 默认选取种子券 2001，等待消费事务完成再下单，复跑时使用原请求号。
say 5 "coupon and order"
COUPON_ID=2001
RECEIVE=$(curl -fsS -X POST "$BASE/api/user-coupons/$COUPON_ID/receive?requestId=smoke-coupon-$TS" \
  -H "Authorization: Bearer $TOKEN")
USER_COUPON_ID=$(printf '%s' "$RECEIVE" | json_get "['data']['userCouponId']")
for ((i=0; i<40; i++)); do
  STATUS=$(curl -fsS "$BASE/api/user-coupons/receipts/$USER_COUPON_ID" -H "Authorization: Bearer $TOKEN" \
    | json_get "['data']['status']")
  [ "$STATUS" != "QUEUING" ] && break
  sleep 0.5
done
[ "$STATUS" = "ISSUED" ] || fail "coupon $USER_COUPON_ID: $STATUS"
COUPON_JSON=",\"userCouponId\":$USER_COUPON_ID"
ORDER=$(curl -fsS -X POST "$BASE/api/orders" \
  -H 'Content-Type: application/json' \
  -H "Authorization: Bearer $TOKEN" \
  -d "{\"productId\":1001,\"quantity\":1,\"requestId\":\"smoke-order-$TS\"$COUPON_JSON}")
printf '%s' "$ORDER" | grep -q '"code":200' || fail "create order"
ORDER_ID=$(printf '%s' "$ORDER" | json_get "['data']['id']")
PAY=$(curl -fsS -X POST "$BASE/api/orders/$ORDER_ID/pay" -H "Authorization: Bearer $TOKEN")
printf '%s' "$PAY" | grep -q '"code":200' || fail "pay order"
[ "$(printf '%s' "$PAY" | json_get "['data']['status']")" = "1" ] || fail "order not paid"
[ "$(printf '%s' "$ORDER" | json_get "['data']['discountAmount']")" = "1000" ] || fail "coupon not applied"
ok "coupon/order/payment"

# 6. 后台分页查询运动记录，验证管理员数据权限与分页参数
say 6 "admin records"
ADMIN_RECORDS=$(curl -fsS "$BASE/api/admin/records/page?pageNo=1&pageSize=5" -H "Authorization: Bearer $ADMIN_TOKEN")
printf '%s' "$ADMIN_RECORDS" | grep -q '"code":200' || fail "admin records"
ok "admin records"

# 输出累计通过项数量；脚本未中断即代表全链路成功
printf '\nPASS: %s checks\n' "$PASS"
