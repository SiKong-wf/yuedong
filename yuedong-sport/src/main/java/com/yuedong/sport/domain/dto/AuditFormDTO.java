/**
 * 文件说明：运动记录审核请求参数（dto 层）。
 * 职责：承载 PUT /admin/records/{id}/audit 的请求体。
 * 被谁调用：AdminSportController.audit，传入 SportService.audit。
 * 依赖：jakarta.validation、Lombok。
 */
package com.yuedong.sport.domain.dto;

import jakarta.validation.constraints.NotNull;
import lombok.Data;

/**
 * 审核请求参数。
 * 字段：action 审核动作（1 通过、2 判定无效）；reason 审核原因/备注，可空。
 */
@Data
public class AuditFormDTO {
    @NotNull(message = "审核动作不能为空")
    private Integer action;
    private String reason;
}
