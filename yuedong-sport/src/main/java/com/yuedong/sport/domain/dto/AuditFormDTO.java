package com.yuedong.sport.domain.dto;

import jakarta.validation.constraints.NotNull;
import lombok.Data;

@Data
public class AuditFormDTO {
    @NotNull(message = "审核动作不能为空")
    private Integer action;
    private String reason;
}
