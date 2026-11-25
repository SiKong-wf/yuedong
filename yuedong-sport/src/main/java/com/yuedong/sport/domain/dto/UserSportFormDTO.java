/**
 * 文件说明：用户自定义运动表单参数（dto 层）。
 * 职责：承载新增/修改“我的运动”的请求体。
 * 被谁调用：UserSportController，传入 UserSportService。
 * 依赖：jakarta.validation、Lombok。
 */
package com.yuedong.sport.domain.dto;

import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Size;
import lombok.Data;

/**
 * 用户自定义运动表单。
 * 字段：name 运动名称（2~20 字，同一用户下唯一）；icon 图标（可空）。
 */
@Data
public class UserSportFormDTO {
    @NotBlank(message = "运动名称不能为空")
    @Size(min = 2, max = 20, message = "运动名称长度需在2~20字之间")
    private String name;
    @Size(max = 255, message = "图标地址过长")
    private String icon;
}
