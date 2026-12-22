/*
 * 签到位图解析单元测试。
 * 职责：校验 SignBitUtils 的位序换算与连续天数统计，防止位序错位导致签到日历显示错误。
 * 所属层：test。
 * 被谁调用：Maven Surefire 执行。
 * 依赖：JUnit 5、SignBitUtils。
 */
package com.yuedong.points.util;

import org.junit.jupiter.api.Test;

import java.util.List;

import static org.junit.jupiter.api.Assertions.assertEquals;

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
}
