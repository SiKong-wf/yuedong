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

    // 第 1 天位于 30 位字段的最高位（第 29 位）。
    @Test
    void dayOneShouldMapToHighestBit() {
        int bits = 1 << 29; // 30 天字段中第 1 天
        assertEquals(List.of(1), SignBitUtils.signedDays(bits, 30));
    }

    // 第 4 天位于第 26 位。
    @Test
    void dayFourShouldMapToCorrectDay() {
        int bits = 1 << 26; // 30 天字段中第 4 天
        assertEquals(List.of(4), SignBitUtils.signedDays(bits, 30));
    }

    // 低位连续为 1 才有连续签到；中间断开（0b110）应返回 0。
    @Test
    void continuousDaysShouldCountLowBits() {
        assertEquals(3, SignBitUtils.continuousDays(0b111));
        assertEquals(0, SignBitUtils.continuousDays(0b110));
    }
}
