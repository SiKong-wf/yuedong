/*
 * 签到位图解析工具。
 * 职责：把 Redis BITFIELD 读出的整月位图整数，解析为「已签到日期列表」或「连续签到天数」。
 * 所属层：util（无状态工具类）。
 * 被谁调用：SignService#query、SignReconcileService#repairBatch，以及单元测试 SignBitUtilsTest。
 * 依赖：RedisKeys（自然月位图过期时刻常量）。
 */
package com.yuedong.points.util;

import com.yuedong.points.constants.RedisKeys;

import java.time.Instant;
import java.time.YearMonth;
import java.time.ZoneId;
import java.util.ArrayList;
import java.util.Collection;
import java.util.List;
import java.util.concurrent.ThreadLocalRandom;

/**
 * 签到 BitMap 的位序换算工具，纯函数、线程安全。
 *
 * <p>关键约束：位数与日期的映射必须与写入端（SignService 用 {@code SETBIT offset=day-1}）严格一致，
 * 改动位序会导致历史签到数据解析错位。
 */
public final class SignBitUtils {

    private SignBitUtils() {
    }

    /**
     * Redis BITFIELD unsigned(days) 的第 0 位是字段最高位，day=1 对应最高位；返回升序已签到日期（1 起）。
     */
    public static List<Integer> signedDays(int bits, int days) {
        List<Integer> result = new ArrayList<>();
        for (int day = 1; day <= days; day++) {
            int bitPos = days - day;
            if (((bits >>> bitPos) & 1) == 1) {
                result.add(day);
            }
        }
        return result;
    }

    /**
     * 统计从最低位向前的连续 1 个数（最低位对应最后一天，为 0 时返回 0）。
     */
    public static int continuousDays(int bits) {
        int count = 0;
        while ((bits & 1) == 1) {
            count++;
            bits >>>= 1;
        }
        return count;
    }

    /**
     * 统计以最后一次签到为终点的连续签到天数：先跳过月末尚未签到的 0 位，
     * 使本月今天未签时仍展示截至最近一次签到的连续天数；整月无签到返回 0。
     */
    public static int continuousDaysEndingAtLastSign(int bits) {
        if (bits == 0) {
            return 0;
        }
        // 末尾连续 0 的个数＝最后一次签到之后空白天数，整体右移即可对齐到该次签到
        return continuousDays(bits >>> Integer.numberOfTrailingZeros(bits));
    }

    /**
     * 找出「签到记录里有、位图里没有」的日期（允许入参重复、乱序、越界，返回升序去重列表），供对账任务补位。
     */
    public static List<Integer> missingDays(int bits, int days, Collection<Integer> signedDays) {
        return signedDays.stream()
                .filter(day -> day != null && day >= 1 && day <= days)
                .distinct()
                .sorted()
                // 与 signedDays 保持同一套位序：day=1 位于字段最高位
                .filter(day -> ((bits >>> (days - day)) & 1) == 0)
                .toList();
    }

    /**
     * 计算指定自然月签到位图的精准过期时刻：次月 1 号 06:00 + [0, 7200) 秒随机抖动（06:00~08:00 离散过期）。
     *
     * <p>相比固定 40 天 TTL，可避免月末写入导致旧月 key 冗余驻留到下下个月，同时通过随机抖动错开零点抢签与集中淘汰。
     */
    public static Instant monthBitMapExpireAt(YearMonth month) {
        long jitter = ThreadLocalRandom.current().nextLong(RedisKeys.SIGN_EXPIRE_JITTER_SECONDS);
        return monthBitMapExpireAt(month, ZoneId.systemDefault(), jitter);
    }

    /**
     * 确定性重载：便于单元测试覆盖大小月、闰年、跨年与抖动边界。
     */
    public static Instant monthBitMapExpireAt(YearMonth month, ZoneId zone, long jitterSeconds) {
        long boundedJitter = Math.max(0L, Math.min(jitterSeconds, RedisKeys.SIGN_EXPIRE_JITTER_SECONDS - 1));
        return month.plusMonths(1)
                .atDay(1)
                .atTime(RedisKeys.SIGN_EXPIRE_NEXT_MONTH_HOUR, 0)
                .atZone(zone)
                .toInstant()
                .plusSeconds(boundedJitter);
    }
}
