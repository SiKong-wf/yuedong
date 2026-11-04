package com.yuedong.points.util;

import java.util.ArrayList;
import java.util.List;

public final class SignBitUtils {

    private SignBitUtils() {
    }

    /**
     * Redis BITFIELD unsigned(days) 的第 0 位是字段最高位，day=1 对应最高位。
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
