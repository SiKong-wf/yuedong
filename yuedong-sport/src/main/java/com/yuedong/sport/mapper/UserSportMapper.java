/**
 * 文件说明：用户自定义运动 Mapper（mapper 层）。
 * 职责：提供 user_sport 的基础 CRUD，无自定义 SQL。
 * 被谁调用：UserSportService、SportService。
 * 依赖：MyBatis-Plus BaseMapper。
 */
package com.yuedong.sport.mapper;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.yuedong.sport.domain.entity.UserSport;

/**
 * 用户自定义运动 Mapper。
 * 由启动类 @MapperScan 注册；插入时可能因 uk_user_name 唯一索引抛出 DuplicateKeyException。
 */
public interface UserSportMapper extends BaseMapper<UserSport> {
    @org.apache.ibatis.annotations.Select("SELECT * FROM user_sport WHERE id=#{id} FOR UPDATE")
    UserSport lockById(@org.apache.ibatis.annotations.Param("id") Long id);
}
