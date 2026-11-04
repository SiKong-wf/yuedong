#!/usr/bin/env bash
set -euo pipefail

BASE="${1:-http://127.0.0.1:8080}"
TS="$(date +%s)"
PASS=0

say() { printf '\n[%s] %s\n' "$1" "$2"; }
ok() { PASS=$((PASS + 1)); printf '  OK  %s\n' "$1"; }
fail() { printf '  FAIL %s\n' "$1"; exit 1; }

json_get() {
  python -c "import sys,json; d=json.load(sys.stdin); print(eval('d'+sys.argv[1]))" "$1"
}

say 1 "login user"
LOGIN=$(curl -fsS -X POST "$BASE/api/auth/login" \
  -H 'Content-Type: application/json' \
  -d '{"username":"user","password":"user123"}')
TOKEN=$(printf '%s' "$LOGIN" | json_get "['data']['token']")
[ -n "$TOKEN" ] || fail "empty token"
ok "user login"

say 2 "login admin and role guard"
ADMIN_LOGIN=$(curl -fsS -X POST "$BASE/api/auth/login" \
  -H 'Content-Type: application/json' \
  -d '{"username":"admin","password":"admin123"}')
ADMIN_TOKEN=$(printf '%s' "$ADMIN_LOGIN" | json_get "['data']['token']")
ADMIN_RULES=$(curl -fsS "$BASE/api/admin/sport/rules" -H "Authorization: Bearer $ADMIN_TOKEN")
printf '%s' "$ADMIN_RULES" | grep -q '"code":200' || fail "admin rules"
USER_ADMIN_STATUS=$(curl -s -o /dev/null -w '%{http_code}' "$BASE/api/admin/sport/rules" \
  -H "Authorization: Bearer $TOKEN")
[ "$USER_ADMIN_STATUS" = "403" ] || fail "expected 403, got $USER_ADMIN_STATUS"
ok "admin works, normal user gets 403"

say 3 "create sport record"
RECORD=$(curl -fsS -X POST "$BASE/api/sport/records" \
  -H 'Content-Type: application/json' \
  -H "Authorization: Bearer $TOKEN" \
  -d "{\"sportType\":1,\"distance\":5000,\"duration\":1800,\"calories\":320,\"startTime\":\"2026-11-04 18:00:00\",\"endTime\":\"2026-11-04 18:30:00\",\"source\":1,\"clientRecordNo\":\"smoke-$TS\"}")
printf '%s' "$RECORD" | grep -q '"code":200' || fail "create record"
sleep 4
ok "record created and MQ wait"

say 4 "points and sign-in"
TODAY=$(curl -fsS "$BASE/api/points/today" -H "Authorization: Bearer $TOKEN")
printf '%s' "$TODAY" | grep -q '"code":200' || fail "points today"
SIGN=$(curl -sS -X POST "$BASE/api/sign-records" -H "Authorization: Bearer $TOKEN")
printf '%s' "$SIGN" | grep -q '"code":200' || printf '%s' "$SIGN" | grep -q '"code":40005' || fail "sign"
ok "points and sign-in"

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

say 6 "admin records"
ADMIN_RECORDS=$(curl -fsS "$BASE/api/admin/records/page?pageNo=1&pageSize=5" -H "Authorization: Bearer $ADMIN_TOKEN")
printf '%s' "$ADMIN_RECORDS" | grep -q '"code":200' || fail "admin records"
ok "admin records"

printf '\nPASS: %s checks\n' "$PASS"
