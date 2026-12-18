package com.yuedong.user.service;

import com.yuedong.common.exception.BizException;
import com.yuedong.common.exception.ErrorCode;
import com.yuedong.user.config.LoginLockProperties;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.data.redis.core.script.RedisScript;

import java.util.List;
import java.util.concurrent.TimeUnit;

import static org.junit.jupiter.api.Assertions.assertDoesNotThrow;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

@ExtendWith(MockitoExtension.class)
class LoginAttemptServiceTest {

    @Mock
    private StringRedisTemplate redisTemplate;

    private LoginLockProperties properties;
    private LoginAttemptService service;

    @BeforeEach
    void setUp() {
        properties = new LoginLockProperties();
        properties.setMaxAttempts(5);
        properties.setFailWindowMinutes(10);
        properties.setLockMinutes(10);
        service = new LoginAttemptService(redisTemplate, properties);
    }

    @Test
    void checkLockedThrows42900WhenLockKeyHasPositiveTtl() {
        when(redisTemplate.getExpire("yuedong:auth:login:lock:alice", TimeUnit.SECONDS))
                .thenReturn(185L);

        BizException ex = assertThrows(BizException.class, () -> service.checkLocked("  Alice "));
        assertEquals(ErrorCode.SERVER_BUSY, ex.getCode());
        assertTrue(ex.getMessage().contains("4 分钟"));
    }

    @Test
    void checkLockedPassesWhenAccountNotLocked() {
        when(redisTemplate.getExpire("yuedong:auth:login:lock:bob", TimeUnit.SECONDS))
                .thenReturn(-2L);

        assertDoesNotThrow(() -> service.checkLocked("bob"));
    }

    @Test
    @SuppressWarnings("unchecked")
    void recordFailureTracksRemainingAttemptsAndLocksAtThreshold() {
        List<String> keys = List.of("yuedong:auth:login:fail:alice", "yuedong:auth:login:lock:alice");
        when(redisTemplate.execute(any(RedisScript.class), eq(keys), eq("5"), eq("600"), eq("600")))
                .thenReturn(List.of(3L, 0L))
                .thenReturn(List.of(5L, 1L));

        LoginAttemptService.FailureResult third = service.recordFailure("ALICE");
        assertTrue(third.tracked());
        assertFalse(third.locked());
        assertEquals(2, third.remainingAttempts());

        LoginAttemptService.FailureResult fifth = service.recordFailure("alice");
        assertTrue(fifth.tracked());
        assertTrue(fifth.locked());
        assertEquals(0, fifth.remainingAttempts());
        assertEquals(10L, fifth.lockMinutes());
    }

    @Test
    void clearFailuresDeletesBothFailAndLockKeys() {
        service.clearFailures("Alice");
        verify(redisTemplate).delete(List.of("yuedong:auth:login:fail:alice", "yuedong:auth:login:lock:alice"));
    }

    @Test
    void redisFailureFailsOpenWithoutBlockingLogin() {
        when(redisTemplate.getExpire(any(), eq(TimeUnit.SECONDS)))
                .thenThrow(new RuntimeException("redis down"));

        assertDoesNotThrow(() -> service.checkLocked("alice"));
    }
}
