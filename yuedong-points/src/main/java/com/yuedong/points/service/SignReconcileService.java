/*
 * 签到数据对账任务。
 * 职责：每日比对签到表与 Redis 位图，把「表里有、位图里缺」的日期补回位图，修复 Redis 丢数据或位图残缺。
 * 所属层：service（含定时任务）。
 * 被谁调用：Spring 调度器（每日 03:20）；运维也可直接调用 reconcile() 手动修复。
 * 依赖：sport_sign_record 表、Redis 签到位图、RedisLock、SignBitUtils。
 */
package com.yuedong.points.service;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.yuedong.points.constants.RedisKeys;
import com.yuedong.points.domain.entity.SignRecord;
import com.yuedong.points.mapper.SignRecordMapper;
import com.yuedong.points.support.RedisLock;
import com.yuedong.points.util.SignBitUtils;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.data.redis.connection.BitFieldSubCommands;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Service;

import java.time.Duration;
import java.time.LocalDate;
import java.time.YearMonth;
import java.time.format.DateTimeFormatter;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

/**
 * 以签到表为准单向补齐 Redis 位图。
 *
 * <p>为什么需要它：{@code SignService#query} 的按需回填只能覆盖「整键缺失或今日未置位」，
 * 若 Redis 丢失旧位后用户当日又已签到，位图可能处于「key 存在、今天已置位但历史位残缺」状态；定时对账补齐该缺口。
 *
 * <p>关键约束：
 * <ul>
 *   <li>只做单向修复（表 → 位图）：签到以 {@code sport_sign_record} 为持久化事实，位图仅作读加速，因此只补位图缺失位；</li>
 *   <li>按主键游标分批扫描，避免一次将当月全部记录装载进内存；</li>
 *   <li>补位后重设 TTL，防止对账产生永久键。</li>
 * </ul>
 */
@Slf4j
@Service
@RequiredArgsConstructor
public class SignReconcileService {

    private static final DateTimeFormatter MONTH_FORMATTER = DateTimeFormatter.ofPattern("yyyyMM");
    private static final Duration KEY_TTL = Duration.ofDays(RedisKeys.SIGN_TTL_DAYS);
    private static final int BATCH_SIZE = 1000;
    private static final String RECONCILE_LOCK_KEY = RedisKeys.PREFIX + "lock:sign:reconcile";
    private static final Duration RECONCILE_LOCK_TTL = Duration.ofMinutes(10);

    private final StringRedisTemplate redisTemplate;
    private final SignRecordMapper signRecordMapper;
    private final RedisLock redisLock;

    /**
     * 每日 03:20 对账（与榜单重建 03:00 错开），多实例通过分布式锁互斥。
     */
    @Scheduled(cron = "0 20 3 * * ?")
    public void reconcileDaily() {
        boolean executed = redisLock.runIfLocked(RECONCILE_LOCK_KEY, RECONCILE_LOCK_TTL, this::reconcile);
        if (!executed) {
            log.info("签到对账任务已被其他实例执行，跳过");
        }
    }

    /**
     * 扫描当月签到记录并补齐位图缺失位（幂等）。
     *
     * <p>窗口限定当月：签到表本身只保留当月（由 SignRecordCleanupService 每月清理），
     * 扫描量不随历史数据增长。
     */
    public void reconcile() {
        YearMonth current = YearMonth.now();
        LocalDate from = current.atDay(1);
        LocalDate to = current.atEndOfMonth();
        long cursor = 0L;
        int scanned = 0;
        int repairedKeys = 0;
        int repairedDays = 0;
        while (true) {
            List<SignRecord> batch = nextBatch(from, to, cursor);
            if (batch.isEmpty()) {
                break;
            }
            scanned += batch.size();
            int[] stat = repairBatch(batch);
            repairedKeys += stat[0];
            repairedDays += stat[1];
            cursor = batch.get(batch.size() - 1).getId();
        }
        if (repairedDays > 0) {
            log.warn("签到对账发现位图缺失并已补位：窗口={}~{}，扫描记录={}，修复key={}，补位={}",
                    from, to, scanned, repairedKeys, repairedDays);
        } else {
            log.info("签到对账完成，未发现差异：窗口={}~{}，扫描记录={}", from, to, scanned);
        }
    }

    /**
     * 处理一批记录：按「用户 + 月份」聚合后逐 key 比对并补位。
     *
     * @return {@code [修复 key 数, 补写位数]}
     */
    private int[] repairBatch(List<SignRecord> batch) {
        Map<Long, Map<YearMonth, List<Integer>>> grouped = new HashMap<>();
        for (SignRecord record : batch) {
            if (record.getSignDate() == null || record.getUserId() == null) {
                continue;
            }
            grouped.computeIfAbsent(record.getUserId(), k -> new HashMap<>())
                    .computeIfAbsent(YearMonth.from(record.getSignDate()), k -> new ArrayList<>())
                    .add(record.getSignDate().getDayOfMonth());
        }
        int keys = 0;
        int days = 0;
        for (Map.Entry<Long, Map<YearMonth, List<Integer>>> userEntry : grouped.entrySet()) {
            for (Map.Entry<YearMonth, List<Integer>> monthEntry : userEntry.getValue().entrySet()) {
                YearMonth month = monthEntry.getKey();
                int monthDays = month.lengthOfMonth();
                String key = RedisKeys.SIGN + userEntry.getKey() + ":" + month.format(MONTH_FORMATTER);
                int bits = readMonthBits(key, monthDays);
                List<Integer> missing = SignBitUtils.missingDays(bits, monthDays, monthEntry.getValue());
                if (missing.isEmpty()) {
                    continue;
                }
                for (Integer day : missing) {
                    redisTemplate.opsForValue().setBit(key, day - 1L, true);
                }
                redisTemplate.expire(key, KEY_TTL);
                log.debug("签到位图与记录不一致，已补位：userId={}, month={}, missing={}",
                        userEntry.getKey(), month, missing);
                keys++;
                days += missing.size();
            }
        }
        return new int[]{keys, days};
    }

    /**
     * 按主键游标取下一批记录，避免深分页与全量装载。
     */
    private List<SignRecord> nextBatch(LocalDate from, LocalDate to, long cursor) {
        return signRecordMapper.selectList(new LambdaQueryWrapper<SignRecord>()
                .between(SignRecord::getSignDate, from, to)
                .gt(SignRecord::getId, cursor)
                .orderByAsc(SignRecord::getId)
                .last("limit " + BATCH_SIZE));
    }

    /** 读取整月位图整数（第 0 位对应 1 号），无签到时返回 0。 */
    private int readMonthBits(String key, int days) {
        List<Long> result = redisTemplate.opsForValue().bitField(
                key,
                BitFieldSubCommands.create()
                        .get(BitFieldSubCommands.BitFieldType.unsigned(days))
                        .valueAt(0));
        if (result == null || result.isEmpty() || result.get(0) == null) {
            return 0;
        }
        return result.get(0).intValue();
    }
}
