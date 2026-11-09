/**
 * 文件说明：运动记录提交参数（dto 层）。
 * 职责：承载 POST /sport/records 的请求体。
 * 被谁调用：SportController.createRecord，传入 SportService.createRecord。
 * 依赖：Jackson 时间格式化、jakarta.validation。
 */
package com.yuedong.sport.domain.dto;

import com.fasterxml.jackson.annotation.JsonFormat;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import lombok.Data;

import java.time.LocalDateTime;

/**
 * 运动记录提交参数。
 * 字段：sportType 运动类型；distance 距离（米，KM 计分规则必填）；duration 时长（秒）；
 * calories 卡路里（可空）；startTime/endTime 运动起止时间，格式 yyyy-MM-dd HH:mm:ss；
 * source 来源（1 手动、2 设备、3 第三方，默认 1）；clientRecordNo 客户端幂等号（同用户下唯一）；
 * deviceId 设备标识（可空）。
 */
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
