/**
 * 文件说明：登录响应视图（vo 层）。
 * 职责：登录成功后返回 token 与用户信息。
 * 被谁调用：AuthController.login 包装为 R&lt;LoginVO&gt; 返回前端。
 * 依赖：UserVO。
 */
package com.yuedong.user.domain.vo;

import lombok.AllArgsConstructor;
import lombok.Data;
import lombok.NoArgsConstructor;

/**
 * 登录响应。
 * 字段：token 为 JWT 原文，前端需以 Authorization: Bearer &lt;token&gt; 携带；user 为脱敏用户信息。
 */
@Data
@NoArgsConstructor
@AllArgsConstructor
public class LoginVO {
    private String token;
    private UserVO user;
}
