-- 优惠券名额与限领次数反向补偿（发送 MQ 失败、Confirm/Return 失败、死信退券时调用）
-- KEYS[1] 优惠券剩余名额 key（yuedong:coupon:stock:{couponId}）
-- KEYS[2] 用户已领计数 Hash key（yuedong:coupon:received:{couponId}）
-- ARGV[1] userId
-- 返回值：1 补偿完成
local stockKey = KEYS[1]
local receivedKey = KEYS[2]
local userId = tostring(ARGV[1])

-- 仅当库存 key 仍在有效期内才回补，避免过期或暂停清理后重建残缺 key
if redis.call('EXISTS', stockKey) == 1 then
    redis.call('INCR', stockKey)
end

local received = tonumber(redis.call('HGET', receivedKey, userId) or '0')
if received > 0 then
    local remain = redis.call('HINCRBY', receivedKey, userId, -1)
    if remain <= 0 then
        redis.call('HDEL', receivedKey, userId)
    end
end

return 1
