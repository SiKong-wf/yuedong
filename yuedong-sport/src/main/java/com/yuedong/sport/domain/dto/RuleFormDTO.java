/**
 * 文件说明：积分规则表单参数（dto 层）。
 * 职责：承载管理端新增/修改积分规则的请求体。
 * 被谁调用：AdminSportController.saveRule / updateRule，传入 SportService。
 * 依赖：jakarta.validation、Lombok。
 */
package com.yuedong.sport.domain.dto;

import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import lombok.Data;

/**
 * 积分规则表单。
 * 字段：sportType 运动类型；unitValue 每多少个单位计一次分（如每 3km）；
 * unit 计量单位（KM/MIN）；pointsPerUnit 每单位积分；singleCap 单次上限（0 不限）；
 * dailyCap 每日上限（0 不限，交给积分服务执行）；status 状态（1 启用、0 停用）；remark 备注。
 */
@Data
public class RuleFormDTO {
    @NotNull(message = "运动类型不能为空")
    private Integer sportType;
    @NotNull(message = "单位数量不能为空")
    private Integer unitValue;
    @NotBlank(message = "单位不能为空")
    private String unit;
    @NotNull(message = "每单位积分不能为空")
    private Integer pointsPerUnit;
    private Integer singleCap = 0;
    private Integer dailyCap = 0;
    private Integer status = 1;
    private String remark;
}
