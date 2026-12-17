/*
 * 发件箱「认领」的并发测试。
 * 职责：验证多实例同时投递时，同一条消息只会被一个实例认领（不会重复发送）。
 * 所属层：test。
 * 被谁调用：mvn test。
 * 依赖：本地 MySQL（yuedong_sport）。
 */
package com.yuedong.sport.concurrent;

import com.yuedong.sport.mapper.MqOutboxMapper;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.jdbc.core.JdbcTemplate;

import java.util.ArrayList;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.function.IntConsumer;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * 发件箱认领的并发验证。
 *
 * <p>被测的是这条语句：
 * {@code UPDATE mq_outbox SET status = 3 WHERE id = ? AND status = 0}。
 * MySQL 对同一行加行锁，"判断仍为待发"和"改成发送中"在一次更新里完成，
 * 因此并发时只有一个实例能拿到影响行数 1。
 *
 * <p>测试数据故意把 {@code next_retry_at} 设到未来一小时：投递任务只扫
 * {@code next_retry_at <= NOW()} 的行，这样定时任务不会抢走测试行，
 * 干扰「谁能认领成功」的断言。
 */
@SpringBootTest(properties = "spring.cloud.nacos.discovery.enabled=false")
class OutboxClaimConcurrencyTest {

    /** 本轮测试插入的行，用例结束后按 event_id 精确删除。 */
    private final List<String> insertedEventIds = new ArrayList<>();

    @Autowired
    private MqOutboxMapper outboxMapper;
    @Autowired
    private com.yuedong.sport.task.OutboxTask outboxTask;

    @Test
    void lateConfirmCannotCompleteAnotherLease() {
        long id = insertPending();
        assertEquals(1, outboxMapper.claim(id, -10, "old"));
        outboxMapper.recoverStuck();
        assertEquals(1, outboxMapper.claim(id, 60, "new"));
        org.springframework.test.util.ReflectionTestUtils.invokeMethod(outboxTask, "markSentBatch", List.of(id), "old");
        assertEquals("new", outboxMapper.selectById(id).getClaimToken());
        org.springframework.test.util.ReflectionTestUtils.invokeMethod(outboxTask, "markSentBatch", List.of(id), "new");
        assertEquals(1, outboxMapper.selectById(id).getStatus());
    }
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
        assertEquals(3, status, "认领后状态应为「发送中」");
    }

    @Test
    @DisplayName("两个实例认领不同消息可以并行，说明是行级互斥而非全局锁")
    void differentRowsCanBeClaimedConcurrently() throws Exception {
        long first = insertPending();
        long second = insertPending();
        long[] targets = {first, second};
        AtomicInteger claimed = new AtomicInteger();

        runConcurrently(2, i -> {
            if (outboxMapper.claim(targets[i], 60, UUID.randomUUID().toString()) == 1) {
                claimed.incrementAndGet();
            }
        });

        assertEquals(2, claimed.get(), "不同行之间不应互相阻塞");
    }

    /**
     * 插入一条待发消息，并把下次可发送时间推到一小时后，避免被定时任务扫走。
     */
    private long insertPending() {
        String eventId = "test-" + UUID.randomUUID();
        jdbcTemplate.update("INSERT INTO mq_outbox "
                        + "(event_id, exchange, routing_key, payload, status, retry_count, next_retry_at) "
                        + "VALUES (?, 'yuedong.sport.topic', 'sport.record.created', '{}', 0, 0, "
                        + "DATE_ADD(NOW(), INTERVAL 1 HOUR))",
                eventId);
        insertedEventIds.add(eventId);
        return jdbcTemplate.queryForObject(
                "SELECT id FROM mq_outbox WHERE event_id = ?", Long.class, eventId);
    }

    /**
     * 让 N 个线程同一时刻起跑。
     */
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
