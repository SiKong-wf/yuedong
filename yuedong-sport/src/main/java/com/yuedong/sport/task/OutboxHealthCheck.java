/*
 * 发件箱健康巡检。
 * 职责：定期检查 mq_outbox 是否存在「投递卡住」或「彻底失败」，异常时输出可排查的告警日志。
 * 所属层：task（定时任务，只读）。
 * 被谁调用：Spring 调度器（每 10 分钟）。
 * 依赖：MqOutboxMapper。
 */
package com.yuedong.sport.task;

import com.yuedong.sport.mapper.MqOutboxMapper;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

import java.time.LocalTime;

/**
 * 发件箱巡检。
 *
 * <p>判据与理由：
 * <ul>
 *   <li><b>最老待发等待时长 &gt; 120 秒</b>：正常情况 2 秒内就该发出去，留 60 倍余量；
 *       用「年龄」而不是「数量」判断，因为高峰期一次进来几百条是正常的，看数量必然误报。</li>
 *   <li><b>今日新增失败数 &gt; 0</b>：任何一条「重试 10 次仍失败」都意味着有用户没拿到积分，
 *       没有容忍空间；用「今日增量」而不是历史总数，避免老账干扰。</li>
 * </ul>
 *
 * <p>本任务只读，不加分布式锁：多副本同时执行最多日志重复，不影响正确性。
 *
 * <p>异常处理：只记录，不自动修复。失败消息的问题在于「内容或配置本身有问题」，
 * 自动重发只会把坏消息再送一遍；由人看到日志后决定如何处理。
 */
@Slf4j
@Component
@RequiredArgsConstructor
public class OutboxHealthCheck {

    /** 待发消息等待超过该秒数即视为投递卡住。 */
    private static final int OLDEST_PENDING_WARN_SECONDS = 120;
    /** 告警时附带几条失败原因。 */
    private static final int TOP_REASON_LIMIT = 3;

    private final MqOutboxMapper outboxMapper;

    /**
     * 每 10 分钟巡检一次；每小时整点额外打一条正常日志作为「任务存活」心跳。
     */
    @Scheduled(cron = "0 */10 * * * ?")
    public void check() {
        try {
            long pending = outboxMapper.countPending();
            long oldestSeconds = outboxMapper.oldestPendingSeconds();
            long failedToday = outboxMapper.countFailedToday();

            if (failedToday > 0 || oldestSeconds > OLDEST_PENDING_WARN_SECONDS) {
                log.error("发件箱异常：待发={} 条，最老等待={} 秒，今日失败={} 条，失败原因={}",
                        pending, oldestSeconds, failedToday,
                        failedToday > 0 ? outboxMapper.topFailedReasons(TOP_REASON_LIMIT) : "无");
            } else if (LocalTime.now().getMinute() == 0) {
                // 心跳：正常也留痕，日志断档即说明巡检本身挂了
                log.info("发件箱巡检正常：待发={} 条，今日失败=0 条", pending);
            }
        } catch (Exception e) {
            // 巡检自身失败也要记：数据库不可用时最需要知道
            log.error("发件箱巡检执行失败（数据库不可用？）", e);
        }
    }
}
