/*
 * 发件箱投递与清理任务。
 * 职责：定时扫描 mq_outbox 把待发消息投递到 RabbitMQ，并以 Broker 的确认结果更新状态；另负责清理已发历史。
 * 所属层：task（含定时任务）。
 * 被谁调用：Spring 调度器（投递每 2 秒、清理每天 05:00）。
 * 依赖：MqOutboxMapper、RabbitTemplate（需开启 publisher confirm 与 returns）。
 */
package com.yuedong.sport.task;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.baomidou.mybatisplus.core.conditions.update.LambdaUpdateWrapper;
import com.yuedong.sport.domain.entity.MqOutbox;
import com.yuedong.sport.mapper.MqOutboxMapper;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.amqp.core.Message;
import org.springframework.amqp.core.MessageDeliveryMode;
import org.springframework.amqp.core.MessageProperties;
import org.springframework.amqp.rabbit.connection.CorrelationData;
import org.springframework.amqp.rabbit.core.RabbitTemplate;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

import java.nio.charset.StandardCharsets;
import java.time.LocalDateTime;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;

/**
 * 发件箱投递器。
 *
 * <p>状态机：0 待发 →（认领）3 发送中 →（Broker 确认）1 已发 /（失败）0 待发或 2 失败。
 *
 * <p>「发送成功」的判定标准是 **Broker 的 publisher confirm**，而不是 convertAndSend 不抛异常：
 * 队列与消息都是持久化的，因此 ack 在消息落盘之后才返回，ack=true 即代表「已经写到磁盘」。
 * 另外必须检查 {@link CorrelationData#getReturned()}：消息到了交换机但没有队列匹配时，
 * Broker 会先退回、再回 ack=true，只看 ack 会把被丢弃的消息误判为成功。
 *
 * <p>并发控制用「条件更新认领」而不是分布式锁：{@code UPDATE ... WHERE id=? AND status=0}
 * 影响行数为 1 的实例才有权发送，多副本部署天然互斥。
 */
@Slf4j
@Component
@RequiredArgsConstructor
public class OutboxTask {

    /** 单批发送条数：控制单次执行时长，避免长时间占用调度线程。 */
    private static final int BATCH_SIZE = 100;
    /** 认领租约：实例在等待确认期间崩溃，超过该时长后消息回到待发。 */
    private static final int LEASE_SECONDS = 60;
    /** 等待 Broker 确认的超时时间。 */
    private static final long CONFIRM_TIMEOUT_SEC = 5L;
    /** 重试上限，超过转为「失败」并告警。 */
    private static final int MAX_RETRY = 10;
    /** 已发消息保留天数，便于排查「这条到底发没发」。 */
    private static final int RETAIN_DAYS = 7;
    /** 清理批大小，避免大事务。 */
    private static final int CLEANUP_BATCH = 1000;

    private final MqOutboxMapper outboxMapper;
    private final RabbitTemplate rabbitTemplate;

    /**
     * 每 2 秒扫描一次待发消息：先批量异步发出本批认领消息，再共享超时窗口统一收集 Confirm 并批量标记已发送。
     *
     * <p>相比逐条同步等待 Broker fsync 落盘确认，批量流水线投递大幅提高吞吐，且即使 Broker 异常超时，
     * 整批最多等待 {@link #CONFIRM_TIMEOUT_SEC} 秒，不会出现 100 条消息串行卡死 500 秒的问题。</p>
     */
    @Scheduled(fixedDelay = 2000)
    public void relay() {
        int recovered = outboxMapper.recoverStuck();
        if (recovered > 0) {
            log.warn("回收超时未确认的发件箱消息 {} 条", recovered);
        }
        List<MqOutbox> batch = outboxMapper.selectPending(BATCH_SIZE);
        if (batch == null || batch.isEmpty()) {
            return;
        }
        List<InFlightMessage> inFlight = new ArrayList<>(batch.size());
        String token = java.util.UUID.randomUUID().toString();
        for (MqOutbox row : batch) {
            row.setClaimToken(token);
            // 认领失败说明已被其它实例抢到，直接跳过
            if (outboxMapper.claim(row.getId(), LEASE_SECONDS, token) == 0) {
                continue;
            }
            CorrelationData correlation = new CorrelationData(token + ":" + row.getId());
            try {
                rabbitTemplate.send(row.getExchange(), row.getRoutingKey(), toMessage(row), correlation);
                inFlight.add(new InFlightMessage(row, correlation));
            } catch (Exception e) {
                markRetry(row, "发送异常：" + e.getMessage());
            }
        }
        if (inFlight.isEmpty()) {
            return;
        }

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
                    // 到了交换机但没有队列接收：重试也没用，直接转人工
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

        if (!sentIds.isEmpty()) {
            markSentBatch(sentIds, token);
        }
    }

    private record InFlightMessage(MqOutbox row, CorrelationData correlation) {
    }

    /**
     * 把库里存着的 JSON 原样发出：带 JSON 内容类型，消费端用 Jackson 转换器即可还原成事件对象。
     */
    private Message toMessage(MqOutbox row) {
        MessageProperties props = new MessageProperties();
        props.setContentType(MessageProperties.CONTENT_TYPE_JSON);
        props.setContentEncoding(StandardCharsets.UTF_8.name());
        // 显式声明持久化：ack 才代表落盘，而不是「进了内存」
        props.setDeliveryMode(MessageDeliveryMode.PERSISTENT);
        return new Message(row.getPayload().getBytes(StandardCharsets.UTF_8), props);
    }

    private void markSentBatch(List<Long> ids, String token) {
        outboxMapper.update(null, new LambdaUpdateWrapper<MqOutbox>()
                .set(MqOutbox::getStatus, MqOutbox.STATUS_SENT)
                .set(MqOutbox::getSentAt, LocalDateTime.now())
                .set(MqOutbox::getNextRetryAt, null)
                .set(MqOutbox::getLastError, null)
                .eq(MqOutbox::getStatus, MqOutbox.STATUS_SENDING)
                .eq(MqOutbox::getClaimToken, token)
                .set(MqOutbox::getClaimToken, null)
                .in(MqOutbox::getId, ids));
    }

    /**
     * 发送失败：次数未超限则退避后重试，超限转「失败」等人工处理。
     */
    private void markRetry(MqOutbox row, String reason) {
        int retried = (row.getRetryCount() == null ? 0 : row.getRetryCount()) + 1;
        LambdaUpdateWrapper<MqOutbox> wrapper = new LambdaUpdateWrapper<MqOutbox>()
                .set(MqOutbox::getRetryCount, retried)
                .set(MqOutbox::getLastError, truncate(reason))
                .eq(MqOutbox::getStatus, MqOutbox.STATUS_SENDING)
                .eq(MqOutbox::getClaimToken, row.getClaimToken())
                .set(MqOutbox::getClaimToken, null)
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

    /**
     * 不可恢复的失败：直接置为失败，不再重试。
     */
    private void markFailed(MqOutbox row, String reason) {
        outboxMapper.update(null, new LambdaUpdateWrapper<MqOutbox>()
                .set(MqOutbox::getStatus, MqOutbox.STATUS_FAILED)
                .set(MqOutbox::getNextRetryAt, null)
                .set(MqOutbox::getLastError, truncate(reason))
                .eq(MqOutbox::getStatus, MqOutbox.STATUS_SENDING)
                .eq(MqOutbox::getClaimToken, row.getClaimToken())
                .set(MqOutbox::getClaimToken, null)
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
     * 每天 05:00 清理已发历史（保留 7 天用于排查），并顺带巡检失败消息。
     */
    @Scheduled(cron = "0 0 5 * * ?")
    public void cleanup() {
        int total = 0;
        while (true) {
            // 分批删除：一次删几十万行会开大事务、长时间锁表
            int deleted = outboxMapper.delete(new LambdaQueryWrapper<MqOutbox>()
                    .eq(MqOutbox::getStatus, MqOutbox.STATUS_SENT)
                    .lt(MqOutbox::getCreateTime, LocalDateTime.now().minusDays(RETAIN_DAYS))
                    .last("limit " + CLEANUP_BATCH));
            if (deleted <= 0) {
                break;
            }
            total += deleted;
        }
        // 失败消息永不自动删除：它们代表「这笔积分没发出去」，必须有人处理
        Long failed = outboxMapper.selectCount(new LambdaQueryWrapper<MqOutbox>()
                .eq(MqOutbox::getStatus, MqOutbox.STATUS_FAILED));
        if (failed != null && failed > 0) {
            log.error("发件箱存在 {} 条投递失败消息，对应积分可能已丢失，需人工处理", failed);
        }
        log.info("发件箱清理完成，保留 {} 天，删除 {} 行，失败待处理 {} 条", RETAIN_DAYS, total, failed);
    }

    private String truncate(String text) {
        if (text == null) {
            return null;
        }
        return text.length() <= 500 ? text : text.substring(0, 500);
    }
}
