/*
 * 发件箱投递与清理任务。
 * 职责：定时扫描 mq_outbox 并投递至 RabbitMQ，依据 Broker 确认更新状态，并定期清理已发历史。
 * 所属层：task（定时任务）。
 * 被谁调用：Spring 调度器（投递每 2 秒、清理每天 05:00）。
 * 依赖：MqOutboxMapper、RabbitTemplate（需开启 publisher confirm 与 returns）、PlatformTransactionManager。
 */
package com.yuedong.sport.task;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.baomidou.mybatisplus.core.conditions.update.LambdaUpdateWrapper;
import com.yuedong.sport.domain.entity.MqOutbox;
import com.yuedong.sport.mapper.MqOutboxMapper;
import lombok.extern.slf4j.Slf4j;
import org.springframework.amqp.core.Message;
import org.springframework.amqp.core.MessageDeliveryMode;
import org.springframework.amqp.core.MessageProperties;
import org.springframework.amqp.rabbit.connection.CorrelationData;
import org.springframework.amqp.rabbit.core.RabbitTemplate;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.TransactionDefinition;
import org.springframework.transaction.support.TransactionTemplate;

import java.nio.charset.StandardCharsets;
import java.time.LocalDateTime;
import java.util.ArrayList;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;

/**
 * 发件箱投递器。
 *
 * <p>状态机：0 待发 →（认领）3 发送中 →（Broker 确认）1 已发 /（可重试失败）0 待发 /（不可恢复或超限）2 失败。
 *
 * <p>投递成功以 Broker 的 publisher confirm 为准（持久化队列与消息下，ack=true 代表已落盘）；
 * 同时必须检查 {@link CorrelationData#getReturned()}，因为路由不到队列时 Broker 会先退回再返回 ack=true。
 *
 * <p>并发控制基于 {@code FOR UPDATE SKIP LOCKED} + {@code READ COMMITTED} 短事务批量认领并绑定批次
 * {@code claim_token}：提交放锁后再执行 MQ 投递，终态回写校验 {@code claim_token}，防止长 GC 后旧租约覆盖新租约。
 */
@Slf4j
@Component
public class OutboxTask {

    private static final int BATCH_SIZE = 100;
    /** 认领租约（秒）：实例在等待确认期间崩溃后，超时由 recoverStuck 回收重试。 */
    private static final int LEASE_SECONDS = 60;
    private static final long CONFIRM_TIMEOUT_SEC = 5L;
    private static final int MAX_RETRY = 10;
    /** 已发消息保留天数，便于事后排查。 */
    private static final int RETAIN_DAYS = 7;
    /** 分批清理上限，避免单次大事务锁表。 */
    private static final int CLEANUP_BATCH = 1000;
    private static final int MAX_ERROR_LENGTH = 500;

    private final MqOutboxMapper outboxMapper;
    private final RabbitTemplate rabbitTemplate;
    private final TransactionTemplate claimTxTemplate;

    @Autowired
    public OutboxTask(MqOutboxMapper outboxMapper,
                      RabbitTemplate rabbitTemplate,
                      PlatformTransactionManager transactionManager) {
        this(outboxMapper, rabbitTemplate, buildClaimTxTemplate(transactionManager));
    }

    OutboxTask(MqOutboxMapper outboxMapper,
               RabbitTemplate rabbitTemplate,
               TransactionTemplate claimTxTemplate) {
        this.outboxMapper = outboxMapper;
        this.rabbitTemplate = rabbitTemplate;
        this.claimTxTemplate = claimTxTemplate;
    }

    private static TransactionTemplate buildClaimTxTemplate(PlatformTransactionManager transactionManager) {
        TransactionTemplate tx = new TransactionTemplate(transactionManager);
        tx.setPropagationBehavior(TransactionDefinition.PROPAGATION_REQUIRES_NEW);
        // READ COMMITTED 下 FOR UPDATE SKIP LOCKED 不加间隙锁，避免短事务期间阻塞业务侧 INSERT mq_outbox
        tx.setIsolationLevel(TransactionDefinition.ISOLATION_READ_COMMITTED);
        return tx;
    }

    /**
     * 定时扫描并批量流水线投递：短事务认领 → 异步发出 → 共享超时窗口收集 Confirm → 批量标记已发。
     * 整批共享 {@link #CONFIRM_TIMEOUT_SEC} 秒确认窗口，避免 Broker 异常时逐条串行阻塞。
     */
    @Scheduled(fixedDelayString = "${yuedong.outbox.relay-delay-ms:2000}",
               initialDelayString = "${yuedong.outbox.relay-initial-delay-ms:0}")
    public void relay() {
        int recovered = outboxMapper.recoverStuck();
        if (recovered > 0) {
            log.warn("回收超时未确认的发件箱消息 {} 条", recovered);
        }
        String token = UUID.randomUUID().toString();
        List<MqOutbox> batch = claimBatch(token, BATCH_SIZE);
        if (batch.isEmpty()) {
            return;
        }
        List<InFlightMessage> inFlight = dispatchBatch(batch, token);
        if (inFlight.isEmpty()) {
            return;
        }
        List<Long> sentIds = awaitConfirms(inFlight);
        if (!sentIds.isEmpty()) {
            markSentBatch(sentIds, token);
        }
    }

    private List<InFlightMessage> dispatchBatch(List<MqOutbox> batch, String token) {
        List<InFlightMessage> inFlight = new ArrayList<>(batch.size());
        for (MqOutbox row : batch) {
            CorrelationData correlation = new CorrelationData(token + ":" + row.getId());
            try {
                rabbitTemplate.send(row.getExchange(), row.getRoutingKey(), toMessage(row), correlation);
                inFlight.add(new InFlightMessage(row, correlation));
            } catch (Exception e) {
                markRetry(row, "发送异常：" + e.getMessage());
            }
        }
        return inFlight;
    }

    private List<Long> awaitConfirms(List<InFlightMessage> inFlight) {
        long deadlineNanos = System.nanoTime() + TimeUnit.SECONDS.toNanos(CONFIRM_TIMEOUT_SEC);
        List<Long> sentIds = new ArrayList<>(inFlight.size());
        for (InFlightMessage item : inFlight) {
            MqOutbox row = item.row();
            CorrelationData correlation = item.correlation();
            long remainingMs = Math.max(1L, TimeUnit.NANOSECONDS.toMillis(deadlineNanos - System.nanoTime()));
            try {
                CorrelationData.Confirm confirm = correlation.getFuture().get(remainingMs, TimeUnit.MILLISECONDS);
                if (confirm == null || !confirm.isAck()) {
                    markRetry(row, "Broker 未确认：" + (confirm == null ? "null" : confirm.getReason()));
                    continue;
                }
                if (correlation.getReturned() != null) {
                    // 到达交换机但无队列匹配：重试无效，直接转人工
                    markFailed(row, "消息无法路由到队列，请检查 routingKey 与队列绑定");
                    continue;
                }
                sentIds.add(row.getId());
            } catch (TimeoutException e) {
                markRetry(row, "等待 Broker 确认超时");
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
                markRetry(row, "等待确认被中断");
            } catch (Exception e) {
                markRetry(row, "确认异常：" + e.getMessage());
            }
        }
        return sentIds;
    }

    /**
     * 短事务内锁定并批量认领待发消息，提交放锁后再执行 MQ 投递。
     */
    List<MqOutbox> claimBatch(String token, int limit) {
        List<MqOutbox> claimed = claimTxTemplate.execute(status -> {
            List<MqOutbox> locked = outboxMapper.selectPendingForUpdateSkipLocked(limit);
            if (locked == null || locked.isEmpty()) {
                return List.of();
            }
            List<Long> ids = locked.stream().map(MqOutbox::getId).toList();
            outboxMapper.claimBatch(ids, LEASE_SECONDS, token);
            for (MqOutbox row : locked) {
                row.setStatus(MqOutbox.STATUS_SENDING);
                row.setClaimToken(token);
            }
            return locked;
        });
        return claimed == null ? List.of() : claimed;
    }

    private record InFlightMessage(MqOutbox row, CorrelationData correlation) {
    }

    private Message toMessage(MqOutbox row) {
        MessageProperties props = new MessageProperties();
        props.setContentType(MessageProperties.CONTENT_TYPE_JSON);
        props.setContentEncoding(StandardCharsets.UTF_8.name());
        // 显式声明持久化，保证 ack 代表已落盘而非仅入内存
        props.setDeliveryMode(MessageDeliveryMode.PERSISTENT);
        return new Message(row.getPayload().getBytes(StandardCharsets.UTF_8), props);
    }

    private void markSentBatch(List<Long> ids, String token) {
        outboxMapper.update(null, new LambdaUpdateWrapper<MqOutbox>()
                .set(MqOutbox::getStatus, MqOutbox.STATUS_SENT)
                .set(MqOutbox::getSentAt, LocalDateTime.now())
                .set(MqOutbox::getNextRetryAt, null)
                .set(MqOutbox::getLastError, null)
                .set(MqOutbox::getClaimToken, null)
                .eq(MqOutbox::getStatus, MqOutbox.STATUS_SENDING)
                .eq(MqOutbox::getClaimToken, token)
                .in(MqOutbox::getId, ids));
    }

    private void markRetry(MqOutbox row, String reason) {
        int retried = (row.getRetryCount() == null ? 0 : row.getRetryCount()) + 1;
        LambdaUpdateWrapper<MqOutbox> wrapper = new LambdaUpdateWrapper<MqOutbox>()
                .set(MqOutbox::getRetryCount, retried)
                .set(MqOutbox::getLastError, truncate(reason))
                .set(MqOutbox::getClaimToken, null)
                .eq(MqOutbox::getStatus, MqOutbox.STATUS_SENDING)
                .eq(MqOutbox::getClaimToken, row.getClaimToken())
                .eq(MqOutbox::getId, row.getId());
        if (retried >= MAX_RETRY) {
            wrapper.set(MqOutbox::getStatus, MqOutbox.STATUS_FAILED)
                    .set(MqOutbox::getNextRetryAt, null);
            log.error("发件箱消息重试超限，转人工处理，id={}, eventId={}, 原因={}",
                    row.getId(), row.getEventId(), reason);
        } else {
            wrapper.set(MqOutbox::getStatus, MqOutbox.STATUS_PENDING)
                    .set(MqOutbox::getNextRetryAt, LocalDateTime.now().plusSeconds(backoffSeconds(retried)));
            log.warn("发件箱消息发送失败，第 {} 次，id={}, 原因={}", retried, row.getId(), reason);
        }
        outboxMapper.update(null, wrapper);
    }

    private void markFailed(MqOutbox row, String reason) {
        outboxMapper.update(null, new LambdaUpdateWrapper<MqOutbox>()
                .set(MqOutbox::getStatus, MqOutbox.STATUS_FAILED)
                .set(MqOutbox::getNextRetryAt, null)
                .set(MqOutbox::getLastError, truncate(reason))
                .set(MqOutbox::getClaimToken, null)
                .eq(MqOutbox::getStatus, MqOutbox.STATUS_SENDING)
                .eq(MqOutbox::getClaimToken, row.getClaimToken())
                .eq(MqOutbox::getId, row.getId()));
        log.error("发件箱消息不可路由，已转失败，id={}, eventId={}, 原因={}",
                row.getId(), row.getEventId(), reason);
    }

    /**
     * 指数退避：2、4、8…秒，上限 5 分钟。
     */
    private long backoffSeconds(int retried) {
        long seconds = 1L << Math.min(retried, 8);
        return Math.min(seconds, 300L);
    }

    /**
     * 每天 05:00 清理超过保留期的已发历史，并巡检失败消息。
     */
    @Scheduled(cron = "0 0 5 * * ?")
    public void cleanup() {
        int total = 0;
        while (true) {
            // 分批删除，避免大事务长时间锁表
            int deleted = outboxMapper.delete(new LambdaQueryWrapper<MqOutbox>()
                    .eq(MqOutbox::getStatus, MqOutbox.STATUS_SENT)
                    .lt(MqOutbox::getCreateTime, LocalDateTime.now().minusDays(RETAIN_DAYS))
                    .last("limit " + CLEANUP_BATCH));
            if (deleted <= 0) {
                break;
            }
            total += deleted;
        }
        // 失败消息不自动清理，需人工确认对应积分补偿后再处理
        Long failed = outboxMapper.selectCount(new LambdaQueryWrapper<MqOutbox>()
                .eq(MqOutbox::getStatus, MqOutbox.STATUS_FAILED));
        if (failed != null && failed > 0) {
            log.error("发件箱存在 {} 条投递失败消息，对应积分可能已丢失，需人工处理", failed);
        }
        log.info("发件箱清理完成，保留 {} 天，删除 {} 行，失败待处理 {} 条", RETAIN_DAYS, total, failed);
    }

    private String truncate(String text) {
        if (text == null || text.length() <= MAX_ERROR_LENGTH) {
            return text;
        }
        return text.substring(0, MAX_ERROR_LENGTH);
    }
}
