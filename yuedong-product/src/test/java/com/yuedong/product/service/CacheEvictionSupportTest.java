/*
 * 职责：验证缓存失效任务在事务提交后执行，无事务时立即执行。
 * 所属层：test
 * 被谁调用：JUnit 5 测试执行器（mvn test）
 * 依赖：Spring TransactionSynchronizationManager
 */

package com.yuedong.product.service;

import org.junit.jupiter.api.Test;
import org.springframework.transaction.support.TransactionSynchronization;
import org.springframework.transaction.support.TransactionSynchronizationManager;

import java.util.concurrent.atomic.AtomicBoolean;

import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * 事务提交后缓存失效支持组件测试。
 */
class CacheEvictionSupportTest {

    private final CacheEvictionSupport support = new CacheEvictionSupport();

    @Test
    void withoutTransactionShouldRunImmediately() {
        AtomicBoolean executed = new AtomicBoolean(false);

        support.afterCommit(() -> executed.set(true));

        assertTrue(executed.get());
    }

    @Test
    void withTransactionShouldRunOnlyAfterCommit() {
        AtomicBoolean executed = new AtomicBoolean(false);
        TransactionSynchronizationManager.initSynchronization();
        try {
            support.afterCommit(() -> executed.set(true));
            assertFalse(executed.get());

            for (TransactionSynchronization synchronization : TransactionSynchronizationManager.getSynchronizations()) {
                synchronization.afterCommit();
            }
            assertTrue(executed.get());
        } finally {
            TransactionSynchronizationManager.clearSynchronization();
        }
    }
}
