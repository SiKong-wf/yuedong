-- 并发安全的库存与用户限购绝对值重建脚本：
-- 原子剔除已终态（READY/FAILED/CANCELLED）的 pending 项，保留并叠加并发进入的在途预扣，避免重建与热路径预扣互相覆盖。
-- KEYS[1]: stockKey
-- KEYS[2]: countsKey
-- KEYS[3]: pendingKey
-- KEYS[4]: activePendingKey
--
-- ARGV[1]: ttlMillis
-- ARGV[2]: dbAvailableStock (数据库真实余量，已扣除 legacyPending)
-- ARGV[3]: targetMember ("SALE:<id>" | "COUPON:<id>")
-- ARGV[4]: settledCount (N)
-- ARGV[5 .. 4+N]: settledOrderIds
-- ARGV[5+N .. end]: pairs of (userId, dbCount)
--
-- 返回：叠加在途预扣后的最终可用库存

local stockKey = KEYS[1]
local countsKey = KEYS[2]
local pendingKey = KEYS[3]
local activePendingKey = KEYS[4]

local ttl = tonumber(ARGV[1])
if not ttl or ttl < 1 then
    ttl = 1
end
local available = tonumber(ARGV[2]) or 0
local targetMember = ARGV[3]
local settledCount = tonumber(ARGV[4]) or 0

for i = 1, settledCount do
    redis.call('HDEL', pendingKey, ARGV[4 + i])
end

local userCounts = {}
for i = 5 + settledCount, #ARGV, 2 do
    local uid = ARGV[i]
    local cnt = tonumber(ARGV[i + 1]) or 0
    if cnt > 0 then
        userCounts[uid] = (userCounts[uid] or 0) + cnt
    end
end

local pendingAll = redis.call('HGETALL', pendingKey)
local remainingPending = 0
for i = 1, #pendingAll, 2 do
    local val = pendingAll[i + 1]
    local uid, qtyStr = string.match(val, '^([^:]+):([^:]+):')
    local qty = tonumber(qtyStr) or 0
    if uid and qty > 0 then
        available = available - qty
        userCounts[uid] = (userCounts[uid] or 0) + qty
        remainingPending = remainingPending + 1
    end
end

if available < 0 then
    available = 0
end

redis.call('SET', stockKey, tostring(available), 'PX', ttl)
redis.call('DEL', countsKey)
local hasUsers = false
for uid, cnt in pairs(userCounts) do
    if cnt > 0 then
        redis.call('HSET', countsKey, uid, tostring(cnt))
        hasUsers = true
    end
end
if hasUsers then
    redis.call('PEXPIRE', countsKey, ttl)
end

if remainingPending > 0 then
    local pttl = ttl
    if pttl < 86400000 then
        pttl = 86400000
    end
    redis.call('PEXPIRE', pendingKey, pttl)
    redis.call('SADD', activePendingKey, targetMember)
else
    redis.call('SREM', activePendingKey, targetMember)
end

return available
