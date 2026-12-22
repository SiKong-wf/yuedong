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
 * 仅暴露展示字段，不含手机号、密码等敏感信息，可安全用于榜单等公开场景。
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
