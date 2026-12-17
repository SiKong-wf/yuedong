-- 扫描某活动的在途预扣 Hash，返回创建时间早于 cutoffMs 的超时记录（最多 maxItems 条），若 Hash 已空则自动清理活跃集合。
-- KEYS[1]: pendingKey
-- KEYS[2]: activePendingKey
-- ARGV[1]: targetMember ("SALE:<id>" | "COUPON:<id>")
-- ARGV[2]: cutoffMs
-- ARGV[3]: maxItems
--
-- 返回：以换行符分隔的 "orderId:userId:qty:createdAtMs" 列表（无超时返回空串）

local pendingKey = KEYS[1]
local activePendingKey = KEYS[2]
local targetMember = ARGV[1]
local cutoffMs = tonumber(ARGV[2]) or 0
local maxItems = tonumber(ARGV[3]) or 200

local all = redis.call('HGETALL', pendingKey)
if #all == 0 then
    redis.call('SREM', activePendingKey, targetMember)
    return ''
end

local expired = {}
for i = 1, #all, 2 do
    local orderId = all[i]
    local val = all[i + 1]
    local uid, qtyStr, tsStr = string.match(val, '^([^:]+):([^:]+):([^:]+)$')
    local ts = tonumber(tsStr) or 0
    if uid and qtyStr and ts > 0 and ts < cutoffMs then
        expired[#expired + 1] = orderId .. ':' .. uid .. ':' .. qtyStr .. ':' .. tsStr
        if #expired >= maxItems then
            break
        end
    end
end

return table.concat(expired, '\n')
