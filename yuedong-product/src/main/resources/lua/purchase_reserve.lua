-- 统一秒杀/领券纯 Redis 原子预扣脚本：单次 RTT 完成幂等校验、库存与限购扣减、在途登记与回执写入。
-- KEYS[1]: stockKey          (String: 剩余库存)
-- KEYS[2]: countsKey         (Hash: userId -> 已占数量)
-- KEYS[3]: pendingKey        (Hash: orderId -> "userId:qty:nowMs")
-- KEYS[4]: activePendingKey  (Set: "kind:targetId")
-- KEYS[5]: receiptKey        (Hash: kind, userId, targetId, qty, requestId, state, reason, createdAt)
-- KEYS[6]: idemKey           (可选 String: "orderId:targetId:qty"，仅客户端显式传 requestId 时非空)
--
-- ARGV[1]: kind              ("SALE" | "COUPON")
-- ARGV[2]: targetId
-- ARGV[3]: userId
-- ARGV[4]: qty
-- ARGV[5]: limit             (<=0 表示不限购)
-- ARGV[6]: orderId
-- ARGV[7]: requestId
-- ARGV[8]: nowMs
--
-- 返回值格式 "<code>:<id>"：
--   1:<orderId>     新预扣成功
--   2:<prevOrderId> 幂等命中，复用原受理号
--  -1:              已售罄/已领完（stock <= 0）
--  -2:              超出每人限购/限领
--  -3:              参数错误
--  -4:              库存缓存缺失（需回源重建）
--  -5:              剩余库存不足 qty（未售罄，不置本地售罄挡板）
--  -6:              同一请求号更换了活动或数量

local stockKey = KEYS[1]
local countsKey = KEYS[2]
local pendingKey = KEYS[3]
local activePendingKey = KEYS[4]
local receiptKey = KEYS[5]
local idemKey = KEYS[6]

local kind = ARGV[1]
local targetId = ARGV[2]
local userId = ARGV[3]
local qty = tonumber(ARGV[4])
local limit = tonumber(ARGV[5])
local orderId = ARGV[6]
local requestId = ARGV[7]
local nowMs = ARGV[8]

if not qty or qty <= 0 then
    return '-3:'
end

if idemKey and idemKey ~= '' then
    local prev = redis.call('GET', idemKey)
    if prev then
        local prevId, prevTarget, prevQty = string.match(prev, '^([^:]+):([^:]+):([^:]+)$')
        if prevTarget ~= targetId or tonumber(prevQty) ~= qty then
            return '-6:'
        end
        return '2:' .. prevId
    end
end

local stock = tonumber(redis.call('GET', stockKey))
if not stock then
    return '-4:'
end
if stock <= 0 then
    return '-1:'
end
if stock < qty then
    return '-5:'
end

local bought = tonumber(redis.call('HGET', countsKey, userId) or '0')
if limit and limit > 0 and (bought + qty) > limit then
    return '-2:'
end

redis.call('DECRBY', stockKey, qty)
redis.call('HINCRBY', countsKey, userId, qty)

local ttl = redis.call('PTTL', stockKey)
if ttl < 86400000 then
    ttl = 86400000
end
redis.call('PEXPIRE', countsKey, ttl)

redis.call('HSET', pendingKey, orderId, userId .. ':' .. tostring(qty) .. ':' .. nowMs)
redis.call('PEXPIRE', pendingKey, ttl)
redis.call('SADD', activePendingKey, kind .. ':' .. targetId)

redis.call('HSET', receiptKey,
    'kind', kind,
    'userId', userId,
    'targetId', targetId,
    'qty', tostring(qty),
    'requestId', requestId,
    'state', 'QUEUING',
    'reason', '',
    'createdAt', nowMs)
redis.call('PEXPIRE', receiptKey, ttl)

if idemKey and idemKey ~= '' then
    redis.call('SET', idemKey, orderId .. ':' .. targetId .. ':' .. tostring(qty), 'PX', ttl)
end

return '1:' .. orderId
