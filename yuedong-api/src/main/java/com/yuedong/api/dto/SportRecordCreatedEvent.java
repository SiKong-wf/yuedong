/*
 * 文件说明：运动记录创建事件 SportRecordCreatedEvent。
 * 所属层：yuedong-api 跨服务消息契约。
 * 被调用方：sport 服务运动记录入库后发送到 RabbitMQ，points 服务消费并发放积分。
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
 * <p>字段统一说明：eventId 事件唯一标识；recordId 运动记录 ID（消费端以 sport:recordId 作为幂等键）；
 * userId 用户 ID；sportType 运动类型；rawPoints 本次原始积分；dailyCap 该运动类型的每日积分上限；
 * bizDate 业务日期（按运动开始时间取日期）；occurredAt 事件产生时间。</p>
 */
@Data
@Builder
@NoArgsConstructor
@AllArgsConstructor
public class SportRecordCreatedEvent {
    private String eventId;
    private Long recordId;
    private Long userId;
    private Integer sportType;
    private Integer rawPoints;
    private Integer dailyCap;
    private LocalDate bizDate;
    private LocalDateTime occurredAt;
}
