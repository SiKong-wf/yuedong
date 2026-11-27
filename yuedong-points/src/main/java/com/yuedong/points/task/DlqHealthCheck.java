/*
 * 死信队列健康巡检。
 * 职责：定期检查两个死信队列的堆积条数，非 0 即告警——每条死信都对应一笔未入账的积分。
 * 所属层：task（定时任务，只读）。
 * 被谁调用：Spring 调度器（每 10 分钟，错开 5 分钟避免与发件箱巡检同时访问 Broker）。
 * 依赖：AmqpAdmin（查队列信息）、RabbitConfig 的队列名。
 */
package com.yuedong.points.task;

import com.yuedong.points.config.RabbitConfig;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.amqp.core.AmqpAdmin;
import org.springframework.amqp.core.QueueInformation;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

import java.time.LocalTime;

/**
 * 死信队列巡检。
 *
 * <p>为什么必须巡检：死信队列没有任何消费者，消息进去后永远躺着。
 * 每条死信都意味着「某个用户少了一笔积分」，但系统不会报错、不会有异常日志——
 * 没有这个任务，丢失完全是静默的。
 *
 * <p>判据：任意队列条数 &gt; 0 即异常，没有阈值空间。
 *
 * <p>异常处理：只告警，不自动重放。死信意味着消息内容或消费逻辑本身有问题，
 * 自动重放会立即再次失败并回到死信，形成循环，还会拖垮消费者。
 */
@Slf4j
@Component
@RequiredArgsConstructor
public class DlqHealthCheck {

    private final AmqpAdmin amqpAdmin;

    /**
     * 每 10 分钟巡检一次（错开整点 5 分钟）；每小时 :05 额外打一条正常日志作为心跳。
     */
    @Scheduled(cron = "0 5,15,25,35,45,55 * * * ?")
    public void check() {
        try {
            long created = count(RabbitConfig.CREATED_DLQ);
            long invalidated = count(RabbitConfig.INVALIDATED_DLQ);

            if (created > 0 || invalidated > 0) {
                log.error("死信队列有积压：{}={} 条，{}={} 条，对应积分可能已丢失",
                        RabbitConfig.CREATED_DLQ, created,
                        RabbitConfig.INVALIDATED_DLQ, invalidated);
            } else if (LocalTime.now().getMinute() == 5) {
                log.info("死信巡检正常：两个队列均为空");
            }
        } catch (Exception e) {
            // RabbitMQ 不可用时最需要知道，不能让异常静默吞掉
            log.error("死信巡检执行失败（RabbitMQ 不可用？）", e);
        }
    }

    /**
     * 查队列当前消息数；队列尚未声明时返回 0 并告警，避免把「不存在的队列」误判为「空的队列」。
     */
    private long count(String queue) {
        QueueInformation info = amqpAdmin.getQueueInfo(queue);
        if (info == null) {
            log.warn("死信队列 {} 不存在，可能尚未声明或已被删除", queue);
            return 0;
        }
        return info.getMessageCount();
    }
}
