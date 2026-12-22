/**
 * 文件说明：管理端运动记录分页查询参数（dto 层）。
 * 职责：承载 GET /admin/records/page 的过滤条件。
 * 被谁调用：AdminSportController.pageRecords，传入 SportService.pageAdminRecords。
 * 依赖：PageQuery（分页基类）。
 */
package com.yuedong.sport.domain.dto;

import com.yuedong.common.domain.PageQuery;
import lombok.Data;
import lombok.EqualsAndHashCode;
import org.springframework.format.annotation.DateTimeFormat;

import java.time.LocalDateTime;

/** beginTime/endTime 按提交时间过滤，所有过滤字段可空。 */
@Data
@EqualsAndHashCode(callSuper = true)
public class AdminRecordPageQuery extends PageQuery {
    private Long userId;
    private Long userSportId;
    @DateTimeFormat(pattern = "yyyy-MM-dd HH:mm:ss")
    private LocalDateTime beginTime;
    @DateTimeFormat(pattern = "yyyy-MM-dd HH:mm:ss")
    private LocalDateTime endTime;
}
