/*
 * 文件说明：登录密码连续失败计数与临时锁定服务 LoginAttemptService。
 * 所属层：yuedong-user 业务安全组件。
 * 被调用方：UserService#login。
 * 依赖：StringRedisTemplate、LoginLockProperties。
 */
package com.yuedong.user.service;

import com.yuedong.common.exception.BizException;
import com.yuedong.common.exception.ErrorCode;
import com.yuedong.user.config.LoginLockProperties;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.data.redis.core.script.RedisScript;
import org.springframework.stereotype.Service;
import org.springframework.util.StringUtils;

import java.util.List;
import java.util.Locale;
import java.util.concurrent.TimeUnit;

/**
 * 按用户名维度的登录防爆破锁定服务。
 *
 * <p>核心流程：
 * 1. 登录前检查 {@code yuedong:auth:login:lock:{username}}，命中锁定则直接拒绝并提示剩余等待时间；
 * 2. 登录失败（密码错/账号不存在/被禁用统一计入，避免暴露账号是否存在）通过单条 Lua 脚本原子递增
 *    {@code yuedong:auth:login:fail:{username}}，达到阈值后写入锁定键并清理失败计数；
 * 3. 登录成功后立即清空失败计数；Redis 异常时按 fail-open 降级，不阻断正常登录。</p>
 */
@Slf4j
@Service
public class LoginAttemptService {

    public static final String FAIL_KEY_PREFIX = "yuedong:auth:login:fail:";
    public static final String LOCK_KEY_PREFIX = "yuedong:auth:login:lock:";

    /**
     * 原子递增登录失败次数；达到上限时写入锁定键并清零失败计数（解锁后重新拥有完整试错机会）。
     * 返回 {当前失败次数, 是否触发锁定(0/1)}。
     */
    @SuppressWarnings("rawtypes")
    private static final RedisScript<List> RECORD_FAILURE_SCRIPT = RedisScript.of(
            "local fail_key = KEYS[1]\n"
                    + "local lock_key = KEYS[2]\n"
                    + "local max_attempts = tonumber(ARGV[1])\n"
                    + "local window_sec = tonumber(ARGV[2])\n"
                    + "local lock_sec = tonumber(ARGV[3])\n"
                    + "local count = redis.call('INCR', fail_key)\n"
                    + "if count == 1 or redis.call('TTL', fail_key) < 0 then\n"
                    + "    redis.call('EXPIRE', fail_key, window_sec)\n"
                    + "end\n"
                    + "if count >= max_attempts then\n"
                    + "    redis.call('SET', lock_key, '1', 'EX', lock_sec)\n"
                    + "    redis.call('DEL', fail_key)\n"
                    + "    return {count, 1}\n"
                    + "end\n"
                    + "return {count, 0}",
            List.class);

    private final StringRedisTemplate redisTemplate;
    private final LoginLockProperties properties;

    public LoginAttemptService(StringRedisTemplate redisTemplate) {
        this(redisTemplate, new LoginLockProperties());
    }

    @Autowired
    public LoginAttemptService(@Autowired(required = false) StringRedisTemplate redisTemplate,
                               LoginLockProperties properties) {
        this.redisTemplate = redisTemplate;
        this.properties = properties == null ? new LoginLockProperties() : properties;
    }

    /**
     * 登录前检查该用户名是否处于临时锁定状态。
     */
    public void checkLocked(String username) {
        if (!isActive(username)) {
            return;
        }
        String lockKey = lockKey(username);
        try {
            Long ttlSeconds = redisTemplate.getExpire(lockKey, TimeUnit.SECONDS);
            if (ttlSeconds != null && ttlSeconds > 0) {
                throw new BizException(
                        ErrorCode.SERVER_BUSY,
                        "密码连续错误次数过多，账号已临时锁定，请 " + formatWaitTime(ttlSeconds) + " 后再试");
            }
        } catch (BizException e) {
            throw e;
        } catch (Exception e) {
            log.warn("检查账号登录锁定状态失败，降级放行，username={}", normalize(username), e);
        }
    }

    /**
     * 记录一次登录失败并返回最新状态；未启用或 Redis 异常时返回未跟踪状态。
     */
    public FailureResult recordFailure(String username) {
        if (!isActive(username)) {
            return FailureResult.untracked();
        }
        int maxAttempts = Math.max(1, properties.getMaxAttempts());
        long windowSec = Math.max(60L, properties.getFailWindowMinutes() * 60L);
        long lockSec = Math.max(60L, properties.getLockMinutes() * 60L);
        try {
            List<?> raw = redisTemplate.execute(
                    RECORD_FAILURE_SCRIPT,
                    List.of(failKey(username), lockKey(username)),
                    String.valueOf(maxAttempts),
                    String.valueOf(windowSec),
                    String.valueOf(lockSec));
            if (raw == null || raw.size() < 2) {
                return FailureResult.untracked();
            }
            int count = (int) toLong(raw.get(0), 1L);
            boolean locked = toLong(raw.get(1), 0L) == 1L;
            int remaining = Math.max(0, maxAttempts - count);
            return new FailureResult(true, count, locked, remaining, properties.getLockMinutes());
        } catch (Exception e) {
            log.warn("记录登录失败次数异常，降级忽略，username={}", normalize(username), e);
            return FailureResult.untracked();
        }
    }

    /**
     * 登录成功后清除历史失败计数。
     */
    public void clearFailures(String username) {
        if (!isActive(username)) {
            return;
        }
        try {
            redisTemplate.delete(List.of(failKey(username), lockKey(username)));
        } catch (Exception e) {
            log.warn("清理登录失败计数失败，username={}", normalize(username), e);
        }
    }

    private boolean isActive(String username) {
        return properties.isEnabled() && redisTemplate != null && StringUtils.hasText(username);
    }

    static String normalize(String username) {
        return username.trim().toLowerCase(Locale.ROOT);
    }

    static String failKey(String username) {
        return FAIL_KEY_PREFIX + normalize(username);
    }

    static String lockKey(String username) {
        return LOCK_KEY_PREFIX + normalize(username);
    }

    static String formatWaitTime(long ttlSeconds) {
        if (ttlSeconds >= 60) {
            long minutes = (ttlSeconds + 59) / 60;
            return minutes + " 分钟";
        }
        return ttlSeconds + " 秒";
    }

    private long toLong(Object val, long fallback) {
        if (val instanceof Number n) {
            return n.longValue();
        }
        if (val != null) {
            try {
                return Long.parseLong(val.toString());
            } catch (NumberFormatException ignored) {
                return fallback;
            }
        }
        return fallback;
    }

    /**
     * 登录失败记账结果。
     */
    public record FailureResult(boolean tracked, int count, boolean locked, int remainingAttempts, long lockMinutes) {
        public static FailureResult untracked() {
            return new FailureResult(false, 0, false, 0, 0L);
        }
    }
}
