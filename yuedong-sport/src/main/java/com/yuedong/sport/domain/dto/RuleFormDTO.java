package com.yuedong.sport.domain.dto;

import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import lombok.Data;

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
