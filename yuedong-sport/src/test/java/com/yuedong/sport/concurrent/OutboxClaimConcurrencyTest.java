/*
 * 发件箱认领并发测试。
 * 职责：验证单行 CAS 认领、租约令牌防过期回写，以及 FOR UPDATE SKIP LOCKED 批量认领的并发互斥性。
 * 所属层：test。
 * 被谁调用：mvn test。
 * 依赖：本地 MySQL（yuedong_sport）。
 */
package com.yuedong.sport.concurrent;

import com.yuedong.sport.domain.entity.MqOutbox;
import com.yuedong.sport.mapper.MqOutboxMapper;
import com.yuedong.sport.task.OutboxTask;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.TransactionDefinition;
import org.springframework.transaction.support.TransactionTemplate;

import java.util.ArrayList;
import java.util.Collections;
import java.util.HashSet;
import java.util.List;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.function.IntConsumer;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * 发件箱认领并发集成测试。
 *
 * <p>覆盖单行条件更新（{@code WHERE id=? AND status=0}）、{@code claim_token} 租约隔离，
 * 以及 MySQL 8+ {@code FOR UPDATE SKIP LOCKED} 多实例批量认领的零重复与非阻塞行为。
 */
@SpringBootTest(properties = {
        "spring.cloud.nacos.discovery.enabled=false",
        "yuedong.outbox.relay-initial-delay-ms=3600000"
})
class OutboxClaimConcurrencyTest {

    private final List<String> insertedEventIds = new ArrayList<>();

    @Autowired
    private MqOutboxMapper outboxMapper;
    @Autowired
    private OutboxTask outboxTask;
    @Autowired
    private PlatformTransactionManager transactionManager;
    @Autowired
    private JdbcTemplate jdbcTemplate;

    @AfterEach
    void cleanTestData() {
        for (String eventId : insertedEventIds) {
            jdbcTemplate.update("DELETE FROM mq_outbox WHERE event_id = ?", eventId);
        }
        insertedEventIds.clear();
    }

    @Test
    @DisplayName("旧租约延迟确认不能覆盖新租约状态")
    void lateConfirmCannotCompleteAnotherLease() {
        long id = insertPending();
        assertEquals(1, outboxMapper.claim(id, -10, "old"));
        outboxMapper.recoverStuck();
        assertEquals(1, outboxMapper.claim(id, 60, "new"));

        ReflectionTestUtils.invokeMethod(outboxTask, "markSentBatch", List.of(id), "old");
        assertEquals("new", outboxMapper.selectById(id).getClaimToken());

        ReflectionTestUtils.invokeMethod(outboxTask, "markSentBatch", List.of(id), "new");
        assertEquals(MqOutbox.STATUS_SENT, outboxMapper.selectById(id).getStatus());
    }

    @Test
    @DisplayName("5 个实例同时认领同一条消息，只有 1 个成功")
    void onlyOneInstanceClaimsSameRow() throws Exception {
        long id = insertPending();
        AtomicInteger claimed = new AtomicInteger();

        runConcurrently(5, i -> {
            if (outboxMapper.claim(id, 60, UUID.randomUUID().toString()) == 1) {
                claimed.incrementAndGet();
            }
        });

        assertEquals(1, claimed.get(), "同一条消息只能被一个实例认领，否则会重复发送");
        Integer status = jdbcTemplate.queryForObject(
                "SELECT status FROM mq_outbox WHERE id = ?", Integer.class, id);
        assertEquals(MqOutbox.STATUS_SENDING, status, "认领后状态应为「发送中」");
    }

    @Test
    @DisplayName("两个实例认领不同消息可以并行，说明是行级互斥而非全局锁")
    void differentRowsCanBeClaimedConcurrently() throws Exception {
        long[] targets = {insertPending(), insertPending()};
        AtomicInteger claimed = new AtomicInteger();

        runConcurrently(2, i -> {
            if (outboxMapper.claim(targets[i], 60, UUID.randomUUID().toString()) == 1) {
                claimed.incrementAndGet();
            }
        });

        assertEquals(2, claimed.get(), "不同行之间不应互相阻塞");
    }

    @Test
    @DisplayName("SKIP LOCKED：实例 1 持有前 2 行行锁期间，实例 2 不阻塞直接跳过并批量认领后 2 行")
    void skipLockedSkipsLockedRowsWithoutBlocking() throws Exception {
        for (int i = 0; i < 4; i++) {
            insertReadyPending();
        }

        TransactionTemplate rcTx = new TransactionTemplate(transactionManager);
        rcTx.setPropagationBehavior(TransactionDefinition.PROPAGATION_REQUIRES_NEW);
        rcTx.setIsolationLevel(TransactionDefinition.ISOLATION_READ_COMMITTED);

        CountDownLatch tx1Locked = new CountDownLatch(1);
        CountDownLatch tx2Done = new CountDownLatch(1);
        ExecutorService pool = Executors.newFixedThreadPool(2);
        try {
            String token1 = UUID.randomUUID().toString();
            String token2 = UUID.randomUUID().toString();

            Future<List<Long>> f1 = pool.submit(() -> rcTx.execute(status -> {
                List<MqOutbox> locked = outboxMapper.selectPendingForUpdateSkipLocked(2);
                tx1Locked.countDown();
                try {
                    // 持锁等待实例 2 完成认领，验证实例 2 跳过锁行而非阻塞等待
                    assertTrue(tx2Done.await(5, TimeUnit.SECONDS), "实例 2 应跳过锁行立即返回，不应阻塞等待实例 1");
                } catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                }
                List<Long> ids = locked.stream().map(MqOutbox::getId).toList();
                outboxMapper.claimBatch(ids, 60, token1);
                return ids;
            }));

            assertTrue(tx1Locked.await(5, TimeUnit.SECONDS), "实例 1 应快速拿到前 2 行锁");

            List<MqOutbox> batch2 = claimBatchViaTask(token2, 2);
            tx2Done.countDown();

            List<Long> ids1 = f1.get(10, TimeUnit.SECONDS);
            List<Long> ids2 = batch2.stream().map(MqOutbox::getId).toList();

            assertEquals(2, ids1.size(), "实例 1 应认领 2 条");
            assertEquals(2, ids2.size(), "实例 2 应跳过已锁行直接认领另外 2 条");
            assertTrue(Collections.disjoint(ids1, ids2), "两个实例认领的行集必须完全无交集");
            assertBatchClaimed(ids1, token1);
            assertBatchClaimed(ids2, token2);
        } finally {
            pool.shutdownNow();
        }
    }

    @Test
    @DisplayName("5 个实例并发批量认领 10 条待发消息：零重复且全部成功认领")
    void concurrentBatchClaimHasZeroDuplicates() throws Exception {
        Set<Long> seeded = new HashSet<>();
        for (int i = 0; i < 10; i++) {
            seeded.add(insertReadyPending());
        }
        List<Long> allClaimed = Collections.synchronizedList(new ArrayList<>());

        runConcurrently(5, i -> {
            List<MqOutbox> claimed = claimBatchViaTask(UUID.randomUUID().toString(), 4);
            for (MqOutbox row : claimed) {
                allClaimed.add(row.getId());
            }
        });

        Set<Long> uniqueClaimed = new HashSet<>(allClaimed);
        assertEquals(allClaimed.size(), uniqueClaimed.size(), "多实例并发批量认领绝不允许重复认领同一行");
        assertTrue(uniqueClaimed.containsAll(seeded), "本轮插入的 10 条待发消息应全部被认领完");
    }

    @SuppressWarnings("unchecked")
    private List<MqOutbox> claimBatchViaTask(String token, int limit) {
        return (List<MqOutbox>) ReflectionTestUtils.invokeMethod(outboxTask, "claimBatch", token, limit);
    }

    private void assertBatchClaimed(List<Long> ids, String expectedToken) {
        for (Long id : ids) {
            MqOutbox row = outboxMapper.selectById(id);
            assertEquals(MqOutbox.STATUS_SENDING, row.getStatus());
            assertEquals(expectedToken, row.getClaimToken());
        }
    }

    /** 立即可扫描（next_retry_at = NULL），用于 SKIP LOCKED 批量认领测试。 */
    private long insertReadyPending() {
        return insertOutboxRow("test-ready-", true);
    }

    /** 将 next_retry_at 推到 1 小时后，避免后台定时任务抢走测试行。 */
    private long insertPending() {
        return insertOutboxRow("test-", false);
    }

    private long insertOutboxRow(String eventIdPrefix, boolean readyNow) {
        String eventId = eventIdPrefix + UUID.randomUUID();
        String nextRetryExpr = readyNow ? "NULL" : "DATE_ADD(NOW(), INTERVAL 1 HOUR)";
        jdbcTemplate.update("INSERT INTO mq_outbox "
                        + "(event_id, exchange, routing_key, payload, status, retry_count, next_retry_at) "
                        + "VALUES (?, 'yuedong.sport.topic', 'sport.record.created', '{}', 0, 0, " + nextRetryExpr + ")",
                eventId);
        insertedEventIds.add(eventId);
        return jdbcTemplate.queryForObject(
                "SELECT id FROM mq_outbox WHERE event_id = ?", Long.class, eventId);
    }

    private void runConcurrently(int threads, IntConsumer action) throws InterruptedException {
        ExecutorService pool = Executors.newFixedThreadPool(threads);
        CountDownLatch start = new CountDownLatch(1);
        CountDownLatch finished = new CountDownLatch(threads);
        for (int i = 0; i < threads; i++) {
            int index = i;
            pool.execute(() -> {
                try {
                    start.await();
                    action.accept(index);
                } catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                } finally {
                    finished.countDown();
                }
            });
        }
        start.countDown();
        assertTrue(finished.await(60, TimeUnit.SECONDS), "并发任务未在 60 秒内完成");
        pool.shutdownNow();
    }
}
