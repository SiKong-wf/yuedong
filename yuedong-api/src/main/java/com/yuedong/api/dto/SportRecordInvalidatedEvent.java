package com.yuedong.api.dto;

import lombok.AllArgsConstructor;
import lombok.Builder;
import lombok.Data;
import lombok.NoArgsConstructor;

import java.time.LocalDate;
import java.time.LocalDateTime;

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
