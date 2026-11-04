package com.yuedong.points.util;

import org.junit.jupiter.api.Test;

import java.util.List;

import static org.junit.jupiter.api.Assertions.assertEquals;

class SignBitUtilsTest {

    @Test
    void dayOneShouldMapToHighestBit() {
        int bits = 1 << 29; // 30 天字段中第 1 天
        assertEquals(List.of(1), SignBitUtils.signedDays(bits, 30));
    }

    @Test
    void dayFourShouldMapToCorrectDay() {
        int bits = 1 << 26; // 30 天字段中第 4 天
        assertEquals(List.of(4), SignBitUtils.signedDays(bits, 30));
    }

    @Test
    void continuousDaysShouldCountLowBits() {
        assertEquals(3, SignBitUtils.continuousDays(0b111));
        assertEquals(0, SignBitUtils.continuousDays(0b110));
    }
}
