/*
 * 签到记录 Mapper。
 * 职责：提供 sport_sign_record 的基础 CRUD，无自定义 SQL。
 * 所属层：mapper。
 * 被谁调用：SignService（继承 ServiceImpl 后使用）。
 * 依赖：MyBatis-Plus BaseMapper。
 */
package com.yuedong.points.mapper;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.yuedong.points.domain.entity.SignRecord;

/**
 * 签到记录数据访问接口。
 *
 * <p>约束：表上 {@code uk_user_date(user_id, sign_date)} 唯一索引是 Redis 去重之外的第二道防线，
 * 插入冲突由 SignService 捕获后忽略。
 */
public interface SignRecordMapper extends BaseMapper<SignRecord> {
}
