/**
 * 文件说明：用户信息视图（vo 层）。
 * 职责：向前端返回脱敏后的用户资料。
 * 被谁调用：UserService.toVO 组装，经 AuthController、UserController 返回。
 * 依赖：无。
 */
package com.yuedong.user.domain.vo;

import com.fasterxml.jackson.databind.annotation.JsonSerialize;
import com.fasterxml.jackson.databind.ser.std.ToStringSerializer;
import lombok.Data;

/**
 * 用户信息视图。
 * 字段：id、username、nickname、avatar、role；刻意不包含 password 与 status。
 */
@Data
public class UserVO {
    @JsonSerialize(using = ToStringSerializer.class)
    private Long id;
    private String username;
    private String nickname;
    private String avatar;
    private String role;
}
