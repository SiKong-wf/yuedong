/**
 * 文件说明：运动类型 Mapper（mapper 层）。
 * 职责：提供 sport_type 的基础 CRUD，无自定义 SQL。
 * 被谁调用：SportService（列表查询、规则校验、类型名映射）。
 * 依赖：MyBatis-Plus BaseMapper。
 */
package com.yuedong.sport.mapper;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.yuedong.sport.domain.entity.SportType;

/**
 * 运动类型 Mapper。
 * 由启动类 @MapperScan 注册。
 */
public interface SportTypeMapper extends BaseMapper<SportType> {
}
