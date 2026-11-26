/*
 * 签到位图解析工具。
 * 职责：把 Redis BITFIELD 读出的整月位图整数，解析为「已签到日期列表」或「连续签到天数」。
 * 所属层：util（无状态工具类）。
 * 被谁调用：SignService#query、SignService#countSignDays，以及单元测试 SignBitUtilsTest。
 * 依赖：无。
 */
package com.yuedong.points.util;

import java.util.ArrayList;
import java.util.Collection;
import java.util.List;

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
     * Redis BITFIELD unsigned(days) 的第 0 位是字段最高位，day=1 对应最高位。
     *
     * @param bits 位图整数
     * @param days 当月天数（字段宽度）
     * @return 升序的已签到日期（1 起）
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
     * 统计从最后一天向前连续签到天数；bits 的低位对应最后一天。
     *
     * @param bits 只包含「截至今日」位数的位图整数
     * @return 连续签到天数，最低位为 0 时返回 0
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
     * 统计「以最后一次签到为终点」的连续签到天数。
     *
     * <p>与 {@link #continuousDays(int)} 的区别：先跳过月末尚未签到的那几个 0 位。
     * 用于签到日历展示——本月今天没签时，应显示截至昨天（最后一次签到）的连续天数，
     * 而不是因为今天没签就直接显示 0。
     *
     * @param bits 整月位图整数（第 0 位为 1 号）
     * @return 连续签到天数，整月无签到时返回 0
     */
    public static int continuousDaysEndingAtLastSign(int bits) {
        if (bits == 0) {
            return 0;
        }
        // 末尾连续 0 的个数＝最后一次签到之后空白天数，整体右移即可对齐到该次签到
        return continuousDays(bits >>> Integer.numberOfTrailingZeros(bits));
    }

    /**
     * 找出「签到记录里有、位图里没有」的日期，供对账任务补位。
     *
     * @param bits       整月位图整数
     * @param days       当月天数（字段宽度，用于把日期换算成位偏移）
     * @param signedDays 签到表里该月已存在的日期（允许重复、乱序、越界值）
     * @return 需要补写的日期，升序去重；无差异时返回空列表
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
}
