/**
 * 文件说明：用户实体（entity 层，对应 yd_user 表）。
 * 职责：承载用户账号数据，供 UserService 与 MyBatis-Plus 使用。
 * 被谁调用：UserMapper 的通用 CRUD、UserService。
 * 依赖：无。
 */
package com.yuedong.user.domain.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

/**
 * 用户实体。
 * 字段说明：id 雪花主键；username 登录名（唯一索引 uk_username）；password 为 BCrypt 哈希；
 * nickname 昵称；avatar 头像地址；role 角色（USER/ADMIN）；status 状态（0 禁用、1 启用）；
 * createTime/updateTime 由数据库默认值维护。
 * 约束：password 只用于服务端校验，任何对外 VO 都不得直接返回。
 */
@Data
@TableName("yd_user")
public class User {
    @TableId(type = IdType.ASSIGN_ID)
    private Long id;
    private String username;
    private String password;
    private String nickname;
    private String avatar;
    private String role;
    private Integer status;
    private LocalDateTime createTime;
    private LocalDateTime updateTime;
}
