-- 原子校验每日总上限和类型上限
-- KEYS[1] 当日总积分 key
-- KEYS[2] 当日类型积分 key
-- ARGV[1] 原始积分
-- ARGV[2] 类型每日上限，0 表示不限制
-- ARGV[3] 每日总上限，0 表示不限制
local totalKey = KEYS[1]
local typeKey = KEYS[2]
local raw = tonumber(ARGV[1])
local typeCap = tonumber(ARGV[2])
local totalCap = tonumber(ARGV[3])

local totalCurrent = tonumber(redis.call('GET', totalKey) or '0')
local typeCurrent = tonumber(redis.call('GET', typeKey) or '0')
local real = raw

if totalCap > 0 then
    if totalCurrent >= totalCap then
        return 0
    end
    real = math.min(real, totalCap - totalCurrent)
end

if typeCap > 0 then
    if typeCurrent >= typeCap then
        return 0
    end
    real = math.min(real, typeCap - typeCurrent)
end

if real <= 0 then
    return 0
end

redis.call('INCRBY', totalKey, real)
redis.call('EXPIRE', totalKey, 172800)
redis.call('INCRBY', typeKey, real)
redis.call('EXPIRE', typeKey, 172800)
return real
