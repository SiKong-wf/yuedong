-- 原子校验并累加当日运动积分上限（按 sportRecordId 幂等）
-- KEYS[1] 当日运动积分 Hash key
-- ARGV[1] 本次原始积分
-- ARGV[2] 每日运动积分上限，0 表示不限制
-- ARGV[3] 运动记录 id（用于 Hash field 幂等占位，避免死机重投重复占用当日额度）
-- 返回值：实发积分（正数）/ 0（额度已满或无需计分）/ -1（key 不存在，需先回填后重试）
local key = KEYS[1]
local raw = tonumber(ARGV[1])
local cap = tonumber(ARGV[2])
local recordId = tostring(ARGV[3])

if raw <= 0 then
    return 0
end

-- 计数 key 缺失时不下发额度：若直接从 0 开始累加，实例切换或误删后当天额度会被重复使用。
-- 用 -1 通知调用方先用数据库流水回填，再重试本脚本，常规路径因此只需一次往返。
if redis.call('EXISTS', key) == 0 then
    return -1
end

-- 同一 recordId 若已在 Hash 中占位（例如上次占用额度后未及落库即宕机，MQ 重投回来），
-- 直接返回上次分配的分值，既不漏发也不重复占用每日额度。
local existing = redis.call('HGET', key, recordId)
if existing then
    redis.call('EXPIRE', key, 172800)
    return tonumber(existing)
end

local vals = redis.call('HVALS', key)
local current = 0
for _, v in ipairs(vals) do
    current = current + (tonumber(v) or 0)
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

redis.call('HSET', key, recordId, tostring(real))
redis.call('EXPIRE', key, 172800)
return real
