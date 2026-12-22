/*
 * 签到记录清理任务。
 * 职责：每月清理上一月及更早的签到记录，签到表只保留当月数据。
 * 所属层：service（含定时任务）。
 * 被谁调用：Spring 调度器（每月 1 号 04:00）；运维也可直接调用 cleanup() 手动清理。
 * 依赖：sport_sign_record 表、RedisLock。
 */
package com.yuedong.points.service;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.yuedong.points.constants.RedisKeys;
import com.yuedong.points.domain.entity.SignRecord;
import com.yuedong.points.mapper.SignRecordMapper;
import com.yuedong.points.support.RedisLock;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Service;

import java.time.Duration;
import java.time.LocalDate;
import java.time.YearMonth;

/**
 * 签到记录生命周期管理：只保留当月，历史按月清理。
 *
 * <p>为什么可以清：前端只展示当月签到，位图也只在当月使用；历史「哪天签了到」在
 * {@code sport_points_record} 的签到流水（{@code biz_key = sign:{date}}、{@code points_type = 2}）里永久保留，
 * 本表不是唯一事实来源，只是位图重建与审计的便捷入口。
 *
 * <p>关键约束：
 * <ul>
 *   <li>分批删除：用 {@code LIMIT} 循环，避免一次删除几十万行造成大事务与主从延迟；</li>
 *   <li>幂等：删除条件为「早于本月 1 号」，重复执行不会误删当月数据；</li>
 *   <li>与位图 TTL 对齐：表只留当月，位图保留 40 天，二者不再互相依赖长期数据。</li>
 * </ul>
 */
@Slf4j
@Service
@RequiredArgsConstructor
public class SignRecordCleanupService {

    private static final int BATCH_SIZE = 1000;
    private static final String CLEANUP_LOCK_KEY = RedisKeys.PREFIX + "lock:sign:cleanup";
    private static final Duration CLEANUP_LOCK_TTL = Duration.ofMinutes(10);

    private final SignRecordMapper signRecordMapper;
    private final RedisLock redisLock;

    /**
     * 每月 1 号 04:00 清理历史签到记录，排在榜单重建（03:00）、签到对账（03:20）、赛季归档（03:40）之后。
     */
    @Scheduled(cron = "0 0 4 1 * ?")
    public void cleanupMonthly() {
        boolean executed = redisLock.runIfLocked(CLEANUP_LOCK_KEY, CLEANUP_LOCK_TTL, () -> cleanup());
        if (!executed) {
            log.info("签到记录清理任务已被其他实例执行，跳过");
        }
    }

    /**
     * 分批删除本月之前的签到记录，返回删除总行数。
     */
    public int cleanup() {
        LocalDate firstDayOfMonth = YearMonth.now().atDay(1);
        int total = 0;
        while (true) {
            int deleted = signRecordMapper.delete(new LambdaQueryWrapper<SignRecord>()
                    .lt(SignRecord::getSignDate, firstDayOfMonth)
                    .last("limit " + BATCH_SIZE));
            if (deleted <= 0) {
                break;
            }
            total += deleted;
        }
        if (total > 0) {
            log.info("签到记录清理完成，保留 {} 起的数据，共删除 {} 行", firstDayOfMonth, total);
        } else {
            log.info("签到记录清理完成，无历史数据需要删除（保留 {} 起）", firstDayOfMonth);
        }
        return total;
    }
}
