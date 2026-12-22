/*
 * 文件说明：运动记录失效事件 SportRecordInvalidatedEvent。
 * 所属层：yuedong-api 跨服务消息契约。
 * 被调用方：sport 服务作废运动记录后发送，points 服务消费并扣回已发积分。
 * 依赖：Lombok Builder、java.time。
 */
package com.yuedong.api.dto;

import lombok.AllArgsConstructor;
import lombok.Builder;
import lombok.Data;
import lombok.NoArgsConstructor;

import java.time.LocalDate;
import java.time.LocalDateTime;

/**
 * 消费端以 {@code sport:{recordId}} 关联原积分记录并幂等扣回，{@code bizDate} 为原运动记录业务日期。
 */
@Data
@Builder
@NoArgsConstructor
@AllArgsConstructor
public class SportRecordInvalidatedEvent {
    private String eventId;
    private Long recordId;
    private Long userId;
    private LocalDate bizDate;
    private String reason;
    private LocalDateTime occurredAt;
}
