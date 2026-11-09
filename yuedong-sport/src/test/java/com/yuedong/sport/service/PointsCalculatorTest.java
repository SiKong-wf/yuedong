/**
 * 运动积分计算的单元测试。
 *
 * 覆盖三类计分单位（公里、每 3 公里、分钟）以及单次积分上限，
 * 用于保护 PointsCalculator 的核心计算规则不被后续改动破坏。
 * 测试只构造内存中的规则对象，不依赖数据库或 Spring 容器。
 */
package com.yuedong.sport.service;

import com.yuedong.sport.domain.entity.SportPointsRule;
import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertEquals;

/**
 * 积分计算器测试：每个用例只验证一条计分规则。
 */
class PointsCalculatorTest {

    /** 按公里计分：5000 米、每公里 2 分，应得 10 分。 */
    @Test
    void runKmShouldUseUnitValue() {
        SportPointsRule rule = rule("KM", 1, 2, 20);
        assertEquals(10, PointsCalculator.calculate(5000, 1800, rule));
    }

    /** 骑行按“每 3 公里 1 分”计分：9000 米应得 3 分。 */
    @Test
    void rideShouldUsePerThreeKm() {
        SportPointsRule rule = rule("KM", 3, 1, 20);
        assertEquals(3, PointsCalculator.calculate(9000, 1800, rule));
    }

    /** 健身按分钟计分：30 分钟、每 10 分钟 1 分，应得 3 分。 */
    @Test
    void fitnessShouldUseMinutes() {
        SportPointsRule rule = rule("MIN", 10, 1, 20);
        assertEquals(3, PointsCalculator.calculate(0, 1800, rule));
    }

    /** 单次上限：按单价计算应得 10 分，但规则上限为 5 分。 */
    @Test
    void singleCapShouldApply() {
        SportPointsRule rule = rule("KM", 1, 10, 5);
        assertEquals(5, PointsCalculator.calculate(5000, 1800, rule));
    }

    /** 构造测试用的积分规则，避免每个用例重复 setter。 */
    private SportPointsRule rule(String unit, int unitValue, int pointsPerUnit, int singleCap) {
        SportPointsRule rule = new SportPointsRule();
        rule.setUnit(unit);
        rule.setUnitValue(unitValue);
        rule.setPointsPerUnit(pointsPerUnit);
        rule.setSingleCap(singleCap);
        return rule;
    }
}
