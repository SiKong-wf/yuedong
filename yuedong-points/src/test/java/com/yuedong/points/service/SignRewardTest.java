/*
 * 签到阶梯奖励规则单元测试。
 * 职责：锁定「档位互斥、不叠加、不重复」的语义，防止后续改写成「满足即发」导致重复发分。
 * 所属层：test。
 * 被谁调用：Maven Surefire 执行。
 * 依赖：JUnit 5、SignService#reward。
 */
package com.yuedong.points.service;

import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertEquals;

/**
 * 覆盖三个档位（7/14/28 天）及其相邻天数，确认只有到达档位当天才有奖励。
 */
class SignRewardTest {

    // 到达档位当天给奖励，前后一天都是 0：不会在 8~13 天重复领 7 天档。
    @Test
    void rewardShouldOnlyApplyOnThresholdDay() {
        assertEquals(0, SignService.reward(6));
        assertEquals(10, SignService.reward(7));
        assertEquals(0, SignService.reward(8));
        assertEquals(0, SignService.reward(13));
        assertEquals(0, SignService.reward(15));
        assertEquals(0, SignService.reward(27));
        assertEquals(0, SignService.reward(29));
    }

    // 14 天只发 20 分，不叠加 7 天档的 10 分；28 天同理只发 40 分。
    @Test
    void rewardShouldNotAccumulateAcrossTiers() {
        assertEquals(20, SignService.reward(14));
        assertEquals(40, SignService.reward(28));
    }

    // 第一个档位之前完全没有奖励，保证「每日基础分 1 分」是唯一来源。
    @Test
    void rewardShouldBeZeroBeforeFirstThreshold() {
        for (int day = 1; day < 7; day++) {
            assertEquals(0, SignService.reward(day), "第 " + day + " 天不应有奖励");
        }
    }
}
