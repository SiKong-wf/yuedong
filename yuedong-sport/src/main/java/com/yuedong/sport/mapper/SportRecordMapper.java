/**
 * 文件说明：运动记录 Mapper（mapper 层）。
 * 职责：提供 sport_record 的基础 CRUD，无自定义 SQL。
 * 被谁调用：SportService（继承 ServiceImpl 后通过 baseMapper 调用）。
 * 依赖：MyBatis-Plus BaseMapper。
 */
package com.yuedong.sport.mapper;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.yuedong.sport.domain.entity.SportRecord;

/**
 * 运动记录 Mapper。
 * 由启动类 @MapperScan 注册；插入时可能因 uk_user_client 唯一索引抛出 DuplicateKeyException。
 */
public interface SportRecordMapper extends BaseMapper<SportRecord> {
}
