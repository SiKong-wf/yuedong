-- 消费端落库提交后清理在途记录并推进回执状态为 READY。
-- KEYS[1]: pendingKey
-- KEYS[2]: activePendingKey
-- KEYS[3]: receiptKey
-- ARGV[1]: orderId
-- ARGV[2]: targetMember ("SALE:<id>" | "COUPON:<id>")
-- ARGV[3]: receiptTtlMs

local pendingKey = KEYS[1]
local activePendingKey = KEYS[2]
local receiptKey = KEYS[3]
local orderId = ARGV[1]
local targetMember = ARGV[2]
local receiptTtlMs = tonumber(ARGV[3]) or 86400000

redis.call('HDEL', pendingKey, orderId)
if redis.call('HLEN', pendingKey) == 0 then
    redis.call('SREM', activePendingKey, targetMember)
end

if redis.call('EXISTS', receiptKey) == 1 then
    redis.call('HSET', receiptKey, 'state', 'READY', 'reason', '')
    redis.call('PEXPIRE', receiptKey, receiptTtlMs)
end

return 1
