/**
 * 文件说明：用户表 Mapper（mapper 层）。
 * 职责：提供 yd_user 的基础 CRUD，无自定义 SQL。
 * 被谁调用：UserService（继承 ServiceImpl 后通过 baseMapper 调用）。
 * 依赖：MyBatis-Plus BaseMapper。
 */
package com.yuedong.user.mapper;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.yuedong.user.domain.entity.User;

/**
 * 用户 Mapper。
 * 约束：由启动类 @MapperScan("com.yuedong.user.mapper") 注册为 Bean。
 */
public interface UserMapper extends BaseMapper<User> {
}
