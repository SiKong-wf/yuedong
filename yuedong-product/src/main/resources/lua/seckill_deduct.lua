-- 秒杀原子校验限购并预扣库存
-- KEYS[1] 秒杀库存 key（yuedong:seckill:stock:{seckillId}）
-- KEYS[2] 用户已购计数 Hash key（yuedong:seckill:bought:{seckillId}）
-- ARGV[1] userId
-- ARGV[2] 购买数量 quantity
-- ARGV[3] 每人限购数量 perUserLimit（0 表示不限制）
-- 返回值：1 抢购成功 / -1 库存不足或未预热 / -2 超出每人限购 / -3 数量非法
local stockKey = KEYS[1]
local boughtKey = KEYS[2]
local userId = tostring(ARGV[1])
local qty = tonumber(ARGV[2])
local limit = tonumber(ARGV[3])

if not qty or qty <= 0 then
    return -3
end

local stock = tonumber(redis.call('GET', stockKey))
if not stock or stock < qty then
    return -1
end

local bought = tonumber(redis.call('HGET', boughtKey, userId) or '0')
if limit and limit > 0 and (bought + qty) > limit then
    return -2
end

redis.call('DECRBY', stockKey, qty)
redis.call('HINCRBY', boughtKey, userId, qty)
return 1
