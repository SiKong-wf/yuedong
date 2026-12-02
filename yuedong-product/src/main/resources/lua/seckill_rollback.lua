-- 秒杀名额与库存反向补偿（发送 MQ 失败、死信退单、取消/超时关单时调用）
-- KEYS[1] 秒杀库存 key（yuedong:seckill:stock:{seckillId}）
-- KEYS[2] 用户已购计数 Hash key（yuedong:seckill:bought:{seckillId}）
-- ARGV[1] userId
-- ARGV[2] 退回数量 quantity
-- 返回值：1 补偿完成
local stockKey = KEYS[1]
local boughtKey = KEYS[2]
local userId = tostring(ARGV[1])
local qty = tonumber(ARGV[2])

if not qty or qty <= 0 then
    return 0
end

-- 仅当库存 key 仍在有效期内才回补，避免活动过期清理后重建出残缺 key
if redis.call('EXISTS', stockKey) == 1 then
    redis.call('INCRBY', stockKey, qty)
end

local bought = tonumber(redis.call('HGET', boughtKey, userId) or '0')
if bought > 0 then
    local remain = redis.call('HINCRBY', boughtKey, userId, -qty)
    if remain <= 0 then
        redis.call('HDEL', boughtKey, userId)
    end
end

return 1
