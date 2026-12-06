-- 优惠券原子校验限领并预扣发放名额
-- KEYS[1] 优惠券剩余名额 key（yuedong:coupon:stock:{couponId}）
-- KEYS[2] 用户已领计数 Hash key（yuedong:coupon:received:{couponId}）
-- ARGV[1] userId
-- ARGV[2] 每人限领数量 userLimit（0 表示不限制）
-- 返回值：1 领券成功 / -1 已领完或未预热 / -2 超出每人限领
local stockKey = KEYS[1]
local receivedKey = KEYS[2]
local userId = tostring(ARGV[1])
local limit = tonumber(ARGV[2])

local stock = tonumber(redis.call('GET', stockKey))
if not stock or stock < 1 then
    return -1
end

local received = tonumber(redis.call('HGET', receivedKey, userId) or '0')
if limit and limit > 0 and (received + 1) > limit then
    return -2
end

redis.call('DECR', stockKey)
redis.call('HINCRBY', receivedKey, userId, 1)
return 1
