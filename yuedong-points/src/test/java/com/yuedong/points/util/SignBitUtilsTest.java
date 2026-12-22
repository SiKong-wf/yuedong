/*
 * 签到位图解析单元测试。
 * 职责：校验 SignBitUtils 的位序换算与连续天数统计，防止位序错位导致签到日历显示错误。
 * 所属层：test。
 * 被谁调用：Maven Surefire 执行。
 * 依赖：JUnit 5、SignBitUtils。
 */
package com.yuedong.points.util;

import org.junit.jupiter.api.Test;

import java.time.Instant;
import java.time.YearMonth;
import java.time.ZoneId;
import java.time.ZonedDateTime;
import java.util.List;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * 覆盖 30 天字段下「1 号对应最高位、低位数连续签到」两条核心约定。
 */
class SignBitUtilsTest {

    @Test
    void dayOneShouldMapToHighestBit() {
        int bits = 1 << 29;
        assertEquals(List.of(1), SignBitUtils.signedDays(bits, 30));
    }

    @Test
    void dayFourShouldMapToCorrectDay() {
        int bits = 1 << 26;
        assertEquals(List.of(4), SignBitUtils.signedDays(bits, 30));
    }

    @Test
    void continuousDaysShouldCountLowBits() {
        assertEquals(3, SignBitUtils.continuousDays(0b111));
        assertEquals(0, SignBitUtils.continuousDays(0b110));
    }

    @Test
    void continuousDaysEndingAtLastSignShouldReturnZeroWhenEmpty() {
        assertEquals(0, SignBitUtils.continuousDaysEndingAtLastSign(0));
    }

    @Test
    void continuousDaysEndingAtLastSignShouldSkipUnsignedTail() {
        // 3 天字段：0b110 表示 1 号、2 号已签，3 号（今天）未签 -> 跳过末尾 0 返回 2
        assertEquals(2, SignBitUtils.continuousDaysEndingAtLastSign(0b110));
    }

    @Test
    void continuousDaysEndingAtLastSignShouldStopAtGap() {
        // 4 天字段：0b1010 表示 1 号签、2 号断、3 号签、4 号未签 -> 连续 1 天
        assertEquals(1, SignBitUtils.continuousDaysEndingAtLastSign(0b1010));
    }

    @Test
    void continuousDaysEndingAtLastSignShouldCountWholeMonth() {
        int bits = (1 << 30) - 1;
        assertEquals(30, SignBitUtils.continuousDaysEndingAtLastSign(bits));
    }

    @Test
    void missingDaysShouldReturnAllWhenBitmapEmpty() {
        assertEquals(List.of(1, 3), SignBitUtils.missingDays(0, 3, List.of(1, 3)));
    }

    @Test
    void missingDaysShouldRespectHighBitFirstOrder() {
        int bits = 1 << 2; // 3 天字段中仅 1 号已签
        assertEquals(List.of(2), SignBitUtils.missingDays(bits, 3, List.of(1, 2)));
    }

    @Test
    void missingDaysShouldDeduplicateAndIgnoreOutOfRange() {
        assertEquals(List.of(2), SignBitUtils.missingDays(0, 3, List.of(2, 2, 0, 99)));
    }

    @Test
    void missingDaysShouldBeEmptyWhenConsistent() {
        int bits = (1 << 3) - 1;
        assertEquals(List.of(), SignBitUtils.missingDays(bits, 3, List.of(1, 2, 3)));
    }

    @Test
    void monthBitMapExpireAtShouldTargetNextMonthFirstAtSixWithJitter() {
        ZoneId shanghai = ZoneId.of("Asia/Shanghai");
        // 跨年大月（12 月 31 天 -> 次年 1 月 1 号 06:00 + 300s）
        Instant decExpire = SignBitUtils.monthBitMapExpireAt(YearMonth.of(2026, 12), shanghai, 300);
        assertEquals(ZonedDateTime.of(2027, 1, 1, 6, 5, 0, 0, shanghai).toInstant(), decExpire);

        // 闰年 2 月（29 天 -> 3 月 1 号 06:00）
        Instant leapFebExpire = SignBitUtils.monthBitMapExpireAt(YearMonth.of(2024, 2), shanghai, 0);
        assertEquals(ZonedDateTime.of(2024, 3, 1, 6, 0, 0, 0, shanghai).toInstant(), leapFebExpire);

        // 平年 2 月（28 天 -> 3 月 1 号 06:00）与小月（30 天）
        Instant normalFebExpire = SignBitUtils.monthBitMapExpireAt(YearMonth.of(2026, 2), shanghai, 120);
        assertEquals(ZonedDateTime.of(2026, 3, 1, 6, 2, 0, 0, shanghai).toInstant(), normalFebExpire);

        // 抖动越界保护：负数归零，超过上限截断到 7199s（07:59:59）
        Instant negJitter = SignBitUtils.monthBitMapExpireAt(YearMonth.of(2026, 4), shanghai, -10);
        assertEquals(ZonedDateTime.of(2026, 5, 1, 6, 0, 0, 0, shanghai).toInstant(), negJitter);
        Instant maxJitter = SignBitUtils.monthBitMapExpireAt(YearMonth.of(2026, 4), shanghai, 99999);
        assertEquals(ZonedDateTime.of(2026, 5, 1, 7, 59, 59, 0, shanghai).toInstant(), maxJitter);
    }

    @Test
    void monthBitMapExpireAtRandomShouldFallInsideTwoHourWindow() {
        YearMonth month = YearMonth.of(2026, 12);
        ZoneId zone = ZoneId.systemDefault();
        Instant windowStart = ZonedDateTime.of(2027, 1, 1, 6, 0, 0, 0, zone).toInstant();
        Instant windowEnd = ZonedDateTime.of(2027, 1, 1, 8, 0, 0, 0, zone).toInstant();
        for (int i = 0; i < 50; i++) {
            Instant expireAt = SignBitUtils.monthBitMapExpireAt(month);
            assertFalse(expireAt.isBefore(windowStart), "过期时间不应早于次月 1 号 06:00");
            assertTrue(expireAt.isBefore(windowEnd), "过期时间应早于次月 1 号 08:00");
        }
    }
}
