/**
 * 文件说明：运动记录提交参数（dto 层）。
 * 职责：承载 POST /sport/records 的请求体。
 * 被谁调用：SportController.createRecord，传入 SportService.createRecord。
 * 依赖：jakarta.validation、Lombok。
 */
package com.yuedong.sport.domain.dto;

import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotNull;
import lombok.Data;

/**
 * userSportId 必须为本人启用中的自定义运动；duration 单位为秒；requestId 为可选客户端幂等键。
 */
@Data
public class SportRecordFormDTO {
    @NotNull(message = "请选择我的运动")
    private Long userSportId;
    @NotNull(message = "运动时长不能为空")
    @Min(value = 1, message = "运动时长必须大于0")
    private Integer duration;
    @jakarta.validation.constraints.Size(min = 1, max = 64)
    private String requestId;
}
