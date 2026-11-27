/*
 * 签到数据对账任务。
 * 职责：每日比对签到表与 Redis 位图，把「表里有、位图里缺」的日期补回位图，修复 Redis 丢数据或位图残缺。
 * 所属层：service（含定时任务）。
 * 被谁调用：Spring 调度器（每日 03:20）；运维也可直接调用 reconcile() 手动修复。
 * 依赖：sport_sign_record 表、Redis 签到位图、SignBitUtils。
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
 * 签到对账服务：以签到表为准，单向补齐 Redis 位图。
 *
 * <p>为什么需要它：{@code SignService#query} 的按需回填只能处理「整个 key 不存在」，
 * 而 Redis 被清空后用户又签了一次时，key 会被重新创建、只含最新一天，属于「key 存在但内容残缺」，
 * 按需回填不会触发。定时对账补上这个缺口。
 *
 * <p>关键约束：
 * <ul>
 *   <li>只做单向修复（表 → 位图）。位图有位而表无记录说明落库失败，位图才是业务事实，不回写表，仅记日志；</li>
 *   <li>按主键游标分批扫描，避免把窗口内全部记录一次读进内存；</li>
 *   <li>补位后会重新设置过期时间，防止对账产生永久键。</li>
 * </ul>
 */
@Slf4j
@Service
@RequiredArgsConstructor
public class SignReconcileService {

    // 月份后缀格式，与 SignService、RedisKeys.SIGN 保持一致。
    private static final DateTimeFormatter MONTH_FORMATTER = DateTimeFormatter.ofPattern("yyyyMM");

    // 补位后与签到服务使用同一过期时长，避免对账产生永久键。
    private static final Duration KEY_TTL = Duration.ofDays(RedisKeys.SIGN_TTL_DAYS);

    // 单批读取行数：按主键游标分批推进，避免一次性装载当月全部记录。
    private static final int BATCH_SIZE = 1000;

    // 对账锁：正常耗时秒级，10 分钟只承担「进程崩溃后自动解锁」，不代表任务执行上限。
    private static final String RECONCILE_LOCK_KEY = RedisKeys.PREFIX + "lock:sign:reconcile";
    private static final Duration RECONCILE_LOCK_TTL = Duration.ofMinutes(10);

    private final StringRedisTemplate redisTemplate;
    private final SignRecordMapper signRecordMapper;
    private final RedisLock redisLock;

    /**
     * 每日 03:20 对账；与榜单重建（03:00）错开，避免同时争抢数据库连接。
     *
     * <p>多实例部署时用 Redis 锁保证同一时刻只有一个节点执行，锁 10 分钟后自动失效，避免节点异常后长期占用。
     */
    @Scheduled(cron = "0 20 3 * * ?")
    public void reconcileDaily() {
        // 锁只用于跨实例互斥，抢不到说明别的实例在跑，直接跳过。
        boolean executed = redisLock.runIfLocked(RECONCILE_LOCK_KEY, RECONCILE_LOCK_TTL, this::reconcile);
        if (!executed) {
            log.info("签到对账任务已被其他实例执行，跳过");
        }
    }

    /**
     * 执行一次对账：扫描**当月**签到记录，补齐位图中缺失的日期。
     *
     * <p>窗口限定当月：签到表本身也只保留当月（由 SignRecordCleanupService 每月清理），
     * 因此可恢复的范围天然就是「当月」，扫描量不随数据积累增长。
     * 幂等：重复执行只是重复比对，已补过的位不会再次补写。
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

    /**
     * 读取整月位图整数（第 0 位对应 1 号），无签到时返回 0。
     *
     * <p>与 SignService 中的同名逻辑一致；两处都是「读整月位图」的最小实现，抽公共类收益不大。
     */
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
