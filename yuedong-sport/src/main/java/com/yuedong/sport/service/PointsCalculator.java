package com.yuedong.sport.service;

import com.yuedong.common.exception.BizException;
import com.yuedong.common.exception.ErrorCode;
import com.yuedong.sport.domain.entity.SportPointsRule;

public final class PointsCalculator {

    private PointsCalculator() {
    }

    public static int calculate(Integer distanceM, Integer durationSec, SportPointsRule rule) {
        double units;
        if ("KM".equalsIgnoreCase(rule.getUnit())) {
            if (distanceM == null || distanceM <= 0) {
                throw new BizException(ErrorCode.SPORT_DATA_INVALID, "距离必须大于0");
            }
            units = distanceM / 1000.0 / Math.max(rule.getUnitValue(), 1);
        } else if ("MIN".equalsIgnoreCase(rule.getUnit())) {
            if (durationSec == null || durationSec <= 0) {
                throw new BizException(ErrorCode.SPORT_DATA_INVALID, "时长必须大于0");
            }
            units = durationSec / 60.0 / Math.max(rule.getUnitValue(), 1);
        } else {
            throw new BizException(ErrorCode.SPORT_DATA_INVALID, "积分规则单位错误");
        }
        int points = (int) Math.floor(units) * Math.max(rule.getPointsPerUnit(), 0);
        if (rule.getSingleCap() != null && rule.getSingleCap() > 0) {
            points = Math.min(points, rule.getSingleCap());
        }
        return Math.max(points, 0);
    }
}
