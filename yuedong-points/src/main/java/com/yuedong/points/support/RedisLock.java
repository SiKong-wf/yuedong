/*
 * Redis 分布式锁。
 * 职责：为定时任务提供跨实例互斥，保证同一任务在同一时刻只有一个服务实例执行。
 * 所属层：support。
 * 被谁调用：BoardService（榜单重建）、SignReconcileService（签到对账）、SignRecordCleanupService（签到清理）。
 * 依赖：StringRedisTemplate、lua/unlock.lua。
 */
package com.yuedong.points.support;

import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.core.io.ClassPathResource;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.data.redis.core.script.RedisScript;
import org.springframework.stereotype.Component;

import java.time.Duration;
import java.util.List;
import java.util.UUID;

/**
 * 定时任务用的轻量分布式锁（{@code SET NX EX} + Lua 校验释放）。
 *
 * <p>为什么不用框架锁：这里的任务都是「抢不到就跳过」，不需要阻塞等待、可重入、公平锁；
 * 任务耗时也远小于锁的存活时间，不需要看门狗续期。
 *
 * <p>关于 TTL 的准确含义：**它是「进程崩溃后自动解锁」的兜底，不是任务的执行上限**。
 * Redis 的 key 过期不会中断正在执行的线程，因此超时保护要由任务自己负责（SQL 执行时间上限、
 * 分批循环里检查已耗时），不能指望锁 TTL 把卡死的任务「踢掉」。
 *
 * <p>释放时必须校验持有者：若 A 执行过久导致锁过期、B 已拿到锁，A 结束时若无条件 DEL
 * 会删掉 B 的锁，第三个实例随即可以进入。
 */
@Slf4j
@Component
@RequiredArgsConstructor
public class RedisLock {

    /** 仅当值等于自己的 token 时才删除，避免误删其它实例后来获取的锁。 */
    private static final RedisScript<Long> UNLOCK_SCRIPT =
            RedisScript.of(new ClassPathResource("lua/unlock.lua"), Long.class);

    private final StringRedisTemplate redisTemplate;

    /**
     * 尝试获取锁，不阻塞。
     *
     * @param key 锁 key
     * @param ttl 存活时间：进程崩溃后由此自动释放，不是任务执行上限
     * @return 持有凭证（释放时传回）；返回 {@code null} 表示锁已被其它实例持有
     */
    public String tryLock(String key, Duration ttl) {
        String token = UUID.randomUUID().toString();
        Boolean acquired = redisTemplate.opsForValue().setIfAbsent(key, token, ttl);
        return Boolean.TRUE.equals(acquired) ? token : null;
    }

    /**
     * 释放锁：仅当锁仍由本实例持有时才真正删除。
     *
     * <p>释放失败只记日志——锁会在 TTL 到期后自动消失，不应让清理动作掩盖业务异常。
     */
    public void unlock(String key, String token) {
        if (token == null) {
            return;
        }
        try {
            redisTemplate.execute(UNLOCK_SCRIPT, List.of(key), token);
        } catch (Exception e) {
            log.warn("释放分布式锁失败，等待 TTL 自动过期，key={}", key, e);
        }
    }

    /**
     * 拿到锁才执行任务，任务结束（含异常）自动释放锁。
     *
     * @return {@code true} 表示本次执行了任务；{@code false} 表示锁被其它实例持有，已跳过
     */
    public boolean runIfLocked(String key, Duration ttl, Runnable task) {
        String token = tryLock(key, ttl);
        if (token == null) {
            return false;
        }
        try {
            task.run();
            return true;
        } finally {
            unlock(key, token);
        }
    }
}
