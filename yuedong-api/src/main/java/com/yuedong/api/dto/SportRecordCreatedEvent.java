/*
 * 文件说明：运动记录创建事件 SportRecordCreatedEvent。
 * 所属层：yuedong-api 跨服务消息契约。
 * 被调用方：sport 服务运动记录入库后发送到 RabbitMQ，points 服务消费并按时长发放积分。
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
 * 运动记录创建事件。
 *
 * <p>字段说明：eventId 事件唯一标识；recordId 运动记录 ID（消费端以 sport:recordId 作为幂等键）；
 * userId 用户 ID；userSportId 用户自建运动 ID；durationSec 运动时长（秒）；
 * bizDate 业务日期（提交当天）；occurredAt 事件产生时间。</p>
 */
@Data
@Builder
@NoArgsConstructor
@AllArgsConstructor
public class SportRecordCreatedEvent {
    private String eventId;
    private Long recordId;
    private Long userId;
    private Long userSportId;
    private Integer durationSec;
    private LocalDate bizDate;
    private LocalDateTime occurredAt;
}
