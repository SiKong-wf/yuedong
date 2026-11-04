package com.yuedong.sport.service;

import com.yuedong.sport.domain.entity.SportPointsRule;
import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertEquals;

class PointsCalculatorTest {

    @Test
    void runKmShouldUseUnitValue() {
        SportPointsRule rule = rule("KM", 1, 2, 20);
        assertEquals(10, PointsCalculator.calculate(5000, 1800, rule));
    }

    @Test
    void rideShouldUsePerThreeKm() {
        SportPointsRule rule = rule("KM", 3, 1, 20);
        assertEquals(3, PointsCalculator.calculate(9000, 1800, rule));
    }

    @Test
    void fitnessShouldUseMinutes() {
        SportPointsRule rule = rule("MIN", 10, 1, 20);
        assertEquals(3, PointsCalculator.calculate(0, 1800, rule));
    }

    @Test
    void singleCapShouldApply() {
        SportPointsRule rule = rule("KM", 1, 10, 5);
        assertEquals(5, PointsCalculator.calculate(5000, 1800, rule));
    }

    private SportPointsRule rule(String unit, int unitValue, int pointsPerUnit, int singleCap) {
        SportPointsRule rule = new SportPointsRule();
        rule.setUnit(unit);
        rule.setUnitValue(unitValue);
        rule.setPointsPerUnit(pointsPerUnit);
        rule.setSingleCap(singleCap);
        return rule;
    }
}
