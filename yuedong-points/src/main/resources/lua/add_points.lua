-- 原子校验并累加当日运动积分上限
-- KEYS[1] 当日运动积分 key
-- ARGV[1] 本次原始积分
-- ARGV[2] 每日运动积分上限，0 表示不限制
local key = KEYS[1]
local raw = tonumber(ARGV[1])
local cap = tonumber(ARGV[2])
local current = tonumber(redis.call('GET', key) or '0')

if raw <= 0 then
    return 0
end

local real = raw
if cap > 0 then
    if current >= cap then
        return 0
    end
    real = math.min(real, cap - current)
end

if real <= 0 then
    return 0
end

redis.call('INCRBY', key, real)
redis.call('EXPIRE', key, 172800)
return real
