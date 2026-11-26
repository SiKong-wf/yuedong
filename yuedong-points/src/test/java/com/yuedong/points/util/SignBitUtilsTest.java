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

    // 整月无签到时应返回 0，而不是把末尾的 0 也数进去。
    @Test
    void continuousDaysEndingAtLastSignShouldReturnZeroWhenEmpty() {
        assertEquals(0, SignBitUtils.continuousDaysEndingAtLastSign(0));
    }

    // 今天未签、昨天之前连续签了 2 天：应返回 2（跳过月末那个 0 位）。
    @Test
    void continuousDaysEndingAtLastSignShouldSkipUnsignedTail() {
        // 假设当月 3 天：0b110 表示 1 号、2 号已签，3 号（今天）未签
        assertEquals(2, SignBitUtils.continuousDaysEndingAtLastSign(0b110));
    }

    // 中间断签时只数最后一次签到之前的连续段。
    @Test
    void continuousDaysEndingAtLastSignShouldStopAtGap() {
        // 4 天字段：0b1010 表示 1 号签、2 号断、3 号签、4 号未签 -> 连续 1 天
        assertEquals(1, SignBitUtils.continuousDaysEndingAtLastSign(0b1010));
    }

    // 整月全签（含今天）时应等于当月天数。
    @Test
    void continuousDaysEndingAtLastSignShouldCountWholeMonth() {
        int bits = (1 << 30) - 1; // 30 位全 1
        assertEquals(30, SignBitUtils.continuousDaysEndingAtLastSign(bits));
    }

    // 位图为空时，签到表里的每一天都应判为缺失。
    @Test
    void missingDaysShouldReturnAllWhenBitmapEmpty() {
        assertEquals(List.of(1, 3), SignBitUtils.missingDays(0, 3, List.of(1, 3)));
    }

    // 3 天字段下 1 号位于第 2 位；1 号已签、2 号缺失。
    @Test
    void missingDaysShouldRespectHighBitFirstOrder() {
        int bits = 1 << 2; // 仅 1 号已签
        assertEquals(List.of(2), SignBitUtils.missingDays(bits, 3, List.of(1, 2)));
    }

    // 重复日期只补一次，越界日期直接忽略。
    @Test
    void missingDaysShouldDeduplicateAndIgnoreOutOfRange() {
        assertEquals(List.of(2), SignBitUtils.missingDays(0, 3, List.of(2, 2, 0, 99)));
    }

    // 记录与位图完全一致时应无差异，避免对账任务空转写 Redis。
    @Test
    void missingDaysShouldBeEmptyWhenConsistent() {
        int bits = (1 << 3) - 1; // 3 位全 1
        assertEquals(List.of(), SignBitUtils.missingDays(bits, 3, List.of(1, 2, 3)));
    }
}
