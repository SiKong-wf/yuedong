/*
 * 文件说明：用户简要信息 DTO UserBriefDTO。
 * 所属层：yuedong-api 跨服务契约（DTO）。
 * 被调用方：yuedong-user 内部接口返回，points 服务榜单等场景通过 UserClient 获取。
 * 依赖：Lombok。
 */
package com.yuedong.api.dto;

import lombok.AllArgsConstructor;
import lombok.Data;
import lombok.NoArgsConstructor;

/**
 * 用户简要信息。
 *
 * <p>字段统一说明：id 用户 ID，username 登录名，nickname 昵称，avatar 头像地址。
 * 只暴露展示所需字段，不包含手机号、密码等敏感信息，可安全用于榜单等展示场景。</p>
 */
@Data
@NoArgsConstructor
@AllArgsConstructor
public class UserBriefDTO {
    private Long id;
    private String username;
    private String nickname;
    private String avatar;
}
