-- 条件标记 Redis 回执为 FAILED：仅当当前状态为 QUEUING（或不存在）时更新，绝不覆盖已 READY/CANCELLED 终态。
-- KEYS[1]: receiptKey
-- ARGV[1]: reason
-- ARGV[2]: receiptTtlMs

local receiptKey = KEYS[1]
local reason = ARGV[1] or ''
local receiptTtlMs = tonumber(ARGV[2]) or 86400000

if redis.call('EXISTS', receiptKey) == 0 then
    return 0
end

local state = redis.call('HGET', receiptKey, 'state')
if state == 'READY' or state == 'CANCELLED' then
    return 0
end

redis.call('HSET', receiptKey, 'state', 'FAILED', 'reason', reason)
redis.call('PEXPIRE', receiptKey, receiptTtlMs)
return 1
