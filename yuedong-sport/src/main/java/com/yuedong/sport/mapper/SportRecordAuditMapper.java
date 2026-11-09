/**
 * 文件说明：审核流水 Mapper（mapper 层）。
 * 职责：提供 sport_record_audit 的基础 CRUD，当前仅用于追加审核记录。
 * 被谁调用：SportService.audit。
 * 依赖：MyBatis-Plus BaseMapper。
 */
package com.yuedong.sport.mapper;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.yuedong.sport.domain.entity.SportRecordAudit;

/**
 * 审核流水 Mapper。
 * 由启动类 @MapperScan 注册。
 */
public interface SportRecordAuditMapper extends BaseMapper<SportRecordAudit> {
}
