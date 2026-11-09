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

/**
 * 新建赛季入参。
 *
 * <p>字段说明：name 赛季名称（非空且全表唯一）、beginDate 开始日期、endDate 结束日期（均非空，格式 yyyy-MM-dd）；
 * 起止日期的先后顺序在 Service 层校验，不在注解中表达。
 */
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
