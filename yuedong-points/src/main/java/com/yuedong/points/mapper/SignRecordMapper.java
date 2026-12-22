/*
 * 签到记录 Mapper。
 * 职责：提供 sport_sign_record 的基础 CRUD，无自定义 SQL。
 * 所属层：mapper。
 * 被谁调用：SignService（签到落库与回源）、SignReconcileService（对账）、SignRecordCleanupService（按月清理）。
 * 依赖：MyBatis-Plus BaseMapper。
 */
package com.yuedong.points.mapper;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.yuedong.points.domain.entity.SignRecord;

/**
 * 表上 {@code uk_user_date(user_id, sign_date)} 唯一索引是并发签到的防重约束，
 * 插入冲突由 SignService 捕获后转为 {@code SIGN_DUPLICATE} 业务异常。
 */
public interface SignRecordMapper extends BaseMapper<SignRecord> {
}
