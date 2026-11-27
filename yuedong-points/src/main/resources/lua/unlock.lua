-- 释放分布式锁：只有值仍等于自己的 token 才删除
-- KEYS[1] 锁 key
-- ARGV[1] 持有凭证 token
-- 返回 1 表示已释放；0 表示锁已不属于自己（过期后被他人获取），不做任何修改
if redis.call('GET', KEYS[1]) == ARGV[1] then
    return redis.call('DEL', KEYS[1])
end
return 0
