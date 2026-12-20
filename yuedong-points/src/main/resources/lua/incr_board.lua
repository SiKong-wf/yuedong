-- 原子增量更新实时赛季榜单 ZSet（仅当榜单 key 已存在时才执行，避免在空榜或 Redis 重启瞬间制造“单人残缺榜”）
-- KEYS[1] 赛季榜单 ZSet key
-- KEYS[2] 赛季榜单重建中标记 key（存在时说明正在从汇总表重建，增量需转入补偿队列，避免被旧快照 RENAME 覆盖）
-- ARGV[1] member（反码编码后的 userId）
-- ARGV[2] 积分增量（可正可负）
-- 返回值：1 表示已更新；0 表示榜单 key 不存在或正在重建，调用方需落 board_refresh 兜底
local key = KEYS[1]
local member = ARGV[1]
local delta = tonumber(ARGV[2])

if redis.call('EXISTS', key) == 0 or redis.call('EXISTS', KEYS[2]) == 1 then
    return 0
end

local newScore = tonumber(redis.call('ZINCRBY', key, delta, member))
if newScore == 0 then
    redis.call('ZREM', key, member)
end
return 1
