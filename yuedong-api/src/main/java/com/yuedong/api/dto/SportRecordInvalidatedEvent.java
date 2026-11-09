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
 * 运动记录失效事件。
 *
 * <p>字段统一说明：eventId 事件唯一标识；recordId 被作废的运动记录 ID（消费端据此找到原积分并幂等扣回）；
 * userId 用户 ID；bizDate 原业务日期；reason 作废原因；occurredAt 事件产生时间。</p>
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
