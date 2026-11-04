package com.yuedong.sport.domain.dto;

import com.fasterxml.jackson.annotation.JsonFormat;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import lombok.Data;

import java.time.LocalDateTime;

@Data
public class SportRecordFormDTO {
    @NotNull(message = "运动类型不能为空")
    private Integer sportType;
    private Integer distance;
    @NotNull(message = "运动时长不能为空")
    private Integer duration;
    private Integer calories;
    @NotNull(message = "开始时间不能为空")
    @JsonFormat(pattern = "yyyy-MM-dd HH:mm:ss")
    private LocalDateTime startTime;
    @NotNull(message = "结束时间不能为空")
    @JsonFormat(pattern = "yyyy-MM-dd HH:mm:ss")
    private LocalDateTime endTime;
    private Integer source = 1;
    @NotBlank(message = "客户端记录号不能为空")
    private String clientRecordNo;
    private String deviceId;
}
