/**
 * 文件说明：本人运动记录分页查询参数（dto 层）。
 * 职责：承载 GET /sport/records/page 的过滤条件。
 * 被谁调用：SportController.pageMyRecords，传入 SportService.pageMyRecords。
 * 依赖：PageQuery（分页基类）。
 */
package com.yuedong.sport.domain.dto;

import com.yuedong.common.domain.PageQuery;
import lombok.Data;
import lombok.EqualsAndHashCode;
import org.springframework.format.annotation.DateTimeFormat;

import java.time.LocalDateTime;

/**
 * 本人记录分页查询参数。
 * 字段：userSportId 按我的运动过滤；beginTime/endTime 按提交时间过滤（格式 yyyy-MM-dd HH:mm:ss）。
 * 用户维度由服务端从登录态补齐，前端不能指定他人。
 */
@Data
@EqualsAndHashCode(callSuper = true)
public class SportRecordPageQuery extends PageQuery {
    private Long userSportId;
    @DateTimeFormat(pattern = "yyyy-MM-dd HH:mm:ss")
    private LocalDateTime beginTime;
    @DateTimeFormat(pattern = "yyyy-MM-dd HH:mm:ss")
    private LocalDateTime endTime;
}
