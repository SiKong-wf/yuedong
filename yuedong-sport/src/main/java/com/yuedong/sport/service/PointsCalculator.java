/**
 * 文件说明：运动积分计算器（service 层，无状态工具类）。
 * 职责：按积分规则把距离/时长换算成原始积分。
 * 被谁调用：SportService.calculateRawPoints。
 * 依赖：SportPointsRule 实体、统一业务异常。
 */
package com.yuedong.sport.service;

import com.yuedong.common.exception.BizException;
import com.yuedong.common.exception.ErrorCode;
import com.yuedong.sport.domain.entity.SportPointsRule;

/**
 * 积分计算器。
 * 计算口径：单位数 = 距离(km) 或 时长(min) / unitValue，向下取整后乘以每单位积分；
 * 再按 singleCap 截断（仅当 singleCap &gt; 0），最终结果不小于 0。
 * 约束：unit 只支持 KM 与 MIN；distanceM 单位为米、durationSec 单位为秒。
 * 每日上限 dailyCap 不在此处处理，由积分服务按事件快照执行。
 */
public final class PointsCalculator {

    /** 工具类禁止实例化。 */
    private PointsCalculator() {
    }

    /**
     * 计算单次运动的原始积分。
     *
     * @param distanceM   距离，单位米，unit=KM 时必填且需大于 0
     * @param durationSec 时长，单位秒，unit=MIN 时必填且需大于 0
     * @param rule        启用的积分规则
     * @return 原始积分，已应用单次上限且不小于 0
     * @throws BizException 距离/时长非法或规则单位不支持时抛出 40002
     */
    public static int calculate(Integer distanceM, Integer durationSec, SportPointsRule rule) {
        double units;
        if ("KM".equalsIgnoreCase(rule.getUnit())) {
            if (distanceM == null || distanceM <= 0) {
                throw new BizException(ErrorCode.SPORT_DATA_INVALID, "距离必须大于0");
            }
            // 米转公里，unitValue 最小按 1 处理，防止除零或放大积分
            units = distanceM / 1000.0 / Math.max(rule.getUnitValue(), 1);
        } else if ("MIN".equalsIgnoreCase(rule.getUnit())) {
            if (durationSec == null || durationSec <= 0) {
                throw new BizException(ErrorCode.SPORT_DATA_INVALID, "时长必须大于0");
            }
            // 秒转分钟，不足一个计分单位的部分舍去
            units = durationSec / 60.0 / Math.max(rule.getUnitValue(), 1);
        } else {
            throw new BizException(ErrorCode.SPORT_DATA_INVALID, "积分规则单位错误");
        }
        // 只按完整单位计分，每单位积分负数按 0 处理
        int points = (int) Math.floor(units) * Math.max(rule.getPointsPerUnit(), 0);
        // singleCap 为 0 或缺省表示不限制单次积分
        if (rule.getSingleCap() != null && rule.getSingleCap() > 0) {
            points = Math.min(points, rule.getSingleCap());
        }
        return Math.max(points, 0);
    }
}
