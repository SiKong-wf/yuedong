/*
 * 赛季表单 DTO。
 * 职责：后台新建赛季的请求体，承担入参校验。
 * 所属层：dto。
 * 被谁调用：AdminSeasonController#create（@Valid 校验）-> SeasonService#createSeason。
 * 依赖：Jakarta Validation、Jackson 日期格式。
 */
package com.yuedong.points.domain.dto;

import com.fasterxml.jackson.annotation.JsonFormat;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import lombok.Data;

import java.time.LocalDate;

/** {@code name} 全表唯一；起止日期的先后顺序与区间重叠校验在 Service 层完成。 */
@Data
public class SeasonFormDTO {
    @NotBlank(message = "赛季名称不能为空")
    private String name;
    @NotNull(message = "开始日期不能为空")
    @JsonFormat(pattern = "yyyy-MM-dd")
    private LocalDate beginDate;
    @NotNull(message = "结束日期不能为空")
    @JsonFormat(pattern = "yyyy-MM-dd")
    private LocalDate endDate;
}
