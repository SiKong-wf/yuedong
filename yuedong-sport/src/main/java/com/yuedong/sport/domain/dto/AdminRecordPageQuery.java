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

/**
 * 管理端记录分页查询参数。
 * 字段：userId 指定用户；status 记录状态（0 待计算、1 已计分、2 审核中、3 已失效）；
 * sportType 运动类型；beginTime/endTime 按运动开始时间过滤（格式 yyyy-MM-dd HH:mm:ss）。
 * 所有字段可空，为空时不参与过滤。
 */
@Data
@EqualsAndHashCode(callSuper = true)
public class AdminRecordPageQuery extends PageQuery {
    private Long userId;
    private Integer status;
    private Integer sportType;
    @DateTimeFormat(pattern = "yyyy-MM-dd HH:mm:ss")
    private LocalDateTime beginTime;
    @DateTimeFormat(pattern = "yyyy-MM-dd HH:mm:ss")
    private LocalDateTime endTime;
}
