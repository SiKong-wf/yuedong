/*
 * 签到位图解析工具。
 * 职责：把 Redis BITFIELD 读出的整月位图整数，解析为「已签到日期列表」或「连续签到天数」。
 * 所属层：util（无状态工具类）。
 * 被谁调用：SignService#query、SignService#countSignDays，以及单元测试 SignBitUtilsTest。
 * 依赖：无。
 */
package com.yuedong.points.util;

import java.util.ArrayList;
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
}
