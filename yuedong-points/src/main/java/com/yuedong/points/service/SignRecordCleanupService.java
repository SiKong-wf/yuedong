/*
 * 签到记录清理任务。
 * 职责：清理上一月及更早的签到记录，签到表只保留当月数据。
 * 所属层：service（含定时任务）。
 * 被谁调用：Spring 调度器（每日 04:20，幂等兜底）；运维也可直接调用 cleanup() 手动清理。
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
import java.util.List;

/**
 * 签到记录生命周期管理：只保留当月，历史按月清理。
 *
 * <p>为什么可以清：前端只展示当月签到，连签规则仅统计自然月内（不跨月），位图也仅在当月有效；历史「哪天签了到」在
 * {@code sport_points_record} 的签到流水（{@code biz_key = sign:{date}}、{@code points_type = 2}）里永久保留，
 * 本表不是唯一事实来源，只是当月防重与位图重建的便捷入口。
 *
 * <p>关键约束：
 * <ul>
 *   <li>每日 04:20 调度：避开 03:00 榜重建、03:20 签到对账、03:40 赛季归档与 05:00 发件箱清理；
 *       平时 2~31 号走 {@code idx_sign_date} 索引返回 0 行瞬时退出，1 号若遇发版重启或中断，次日自动续清；</li>
 *   <li>两段式主键分批删除：先走覆盖索引 {@code idx_sign_date} 按 {@code id} 升序取最多 1000 个主键，再按主键批量删，
 *       避免单条大事务锁表与间隙锁阻塞当月新写入，同时设置单次批数上限防止超锁租约；</li>
 *   <li>幂等：删除条件为「早于本月 1 号」，重复执行不会误删当月数据；</li>
 *   <li>与位图过期策略对齐：表只留当月，位图在次月 1 号 06:00~08:00 离散过期，二者不再依赖长期历史数据。</li>
 * </ul>
 */
@Slf4j
@Service
@RequiredArgsConstructor
public class SignRecordCleanupService {

    static final int BATCH_SIZE = 1000;
    static final int MAX_BATCHES_PER_RUN = 500;
    static final String CLEANUP_LOCK_KEY = RedisKeys.PREFIX + "lock:sign:cleanup";
    private static final Duration CLEANUP_LOCK_TTL = Duration.ofMinutes(10);

    private final SignRecordMapper signRecordMapper;
    private final RedisLock redisLock;

    /**
     * 每日 04:20 清理早于本月 1 号的历史签到记录，错开 03:00/03:20/03:40/05:00 其他定时任务，并自带失败次日重试能力。
     */
    @Scheduled(cron = "0 20 4 * * ?")
    public void cleanupDaily() {
        boolean executed = redisLock.runIfLocked(CLEANUP_LOCK_KEY, CLEANUP_LOCK_TTL, () -> cleanup());
        if (!executed) {
            log.info("签到记录清理任务已被其他实例执行，跳过");
        }
    }

    /**
     * 分批删除本月之前的签到记录，返回删除总行数。
     */
    public int cleanup() {
        return cleanupBefore(YearMonth.now().atDay(1));
    }

    int cleanupBefore(LocalDate firstDayOfMonth) {
        int total = 0;
        int batches = 0;
        while (batches < MAX_BATCHES_PER_RUN) {
            List<SignRecord> expiredRows = signRecordMapper.selectList(new LambdaQueryWrapper<SignRecord>()
                    .select(SignRecord::getId)
                    .lt(SignRecord::getSignDate, firstDayOfMonth)
                    .orderByAsc(SignRecord::getId)
                    .last("limit " + BATCH_SIZE));
            if (expiredRows == null || expiredRows.isEmpty()) {
                break;
            }
            List<Long> ids = expiredRows.stream().map(SignRecord::getId).toList();
            int deleted = signRecordMapper.deleteBatchIds(ids);
            total += deleted;
            batches++;
            if (expiredRows.size() < BATCH_SIZE) {
                break;
            }
        }
        if (batches >= MAX_BATCHES_PER_RUN) {
            log.warn("签到记录清理达到单次批数上限（{} 批），已删除 {} 行，剩余数据将在下次 04:20 继续清理（保留 {} 起）",
                    MAX_BATCHES_PER_RUN, total, firstDayOfMonth);
        } else if (total > 0) {
            log.info("签到记录清理完成，保留 {} 起的数据，共删除 {} 行", firstDayOfMonth, total);
        } else {
            log.info("签到记录清理完成，无历史数据需要删除（保留 {} 起）", firstDayOfMonth);
        }
        return total;
    }
}
