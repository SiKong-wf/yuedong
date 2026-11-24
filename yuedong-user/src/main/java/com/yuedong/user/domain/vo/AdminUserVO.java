/**
 * 文件说明：管理端用户列表项视图（vo 层）。
 * 职责：向前端返回用户管理列表所需的脱敏字段。
 * 被谁调用：UserService.pageAdminUsers。
 * 依赖：无。
 */
package com.yuedong.user.domain.vo;

import com.fasterxml.jackson.databind.annotation.JsonSerialize;
import com.fasterxml.jackson.databind.ser.std.ToStringSerializer;
import lombok.Data;

import java.time.LocalDateTime;

/**
 * 管理端用户视图。
 * 字段：id、username、nickname、avatar、role、status、createTime；不包含 password。
 */
@Data
public class AdminUserVO {
    /** 雪花 id 超出 JavaScript 安全整数范围，按字符串返回避免前端精度丢失。 */
    @JsonSerialize(using = ToStringSerializer.class)
    private Long id;
    private String username;
    private String nickname;
    private String avatar;
    private String role;
    private Integer status;
    private LocalDateTime createTime;
}
