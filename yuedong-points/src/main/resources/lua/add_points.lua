-- 原子校验并累加当日运动积分上限
-- KEYS[1] 当日运动积分 key
-- ARGV[1] 本次原始积分
-- ARGV[2] 每日运动积分上限，0 表示不限制
-- 返回值：实发积分（正数）/ 0（额度已满或无需计分）/ -1（key 不存在，需先回填后重试）
local key = KEYS[1]
local raw = tonumber(ARGV[1])
local cap = tonumber(ARGV[2])

if raw <= 0 then
    return 0
end

-- 计数 key 缺失时不下发额度：若直接从 0 开始累加，实例切换或误删后当天额度会被重复使用。
-- 用 -1 通知调用方先用数据库流水回填，再重试本脚本，常规路径因此只需一次往返。
if redis.call('EXISTS', key) == 0 then
    return -1
end

local current = tonumber(redis.call('GET', key) or '0')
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
