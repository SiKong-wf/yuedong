/**
 * 文件说明：积分规则 Mapper（mapper 层）。
 * 职责：提供 sport_points_rule 的基础 CRUD，无自定义 SQL。
 * 被谁调用：SportService。
 * 依赖：MyBatis-Plus BaseMapper。
 */
package com.yuedong.sport.mapper;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.yuedong.sport.domain.entity.SportPointsRule;

/**
 * 积分规则 Mapper。
 * 由启动类 @MapperScan 注册，唯一约束 uk_sport_type 冲突时抛出 DuplicateKeyException。
 */
public interface SportPointsRuleMapper extends BaseMapper<SportPointsRule> {
}
