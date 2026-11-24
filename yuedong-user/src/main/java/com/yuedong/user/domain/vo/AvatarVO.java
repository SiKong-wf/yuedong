/**
 * 文件说明：头像上传结果视图（vo 层）。
 * 职责：向前端返回上传后的头像完整访问 URL。
 * 被谁调用：UserController.uploadAvatar。
 * 依赖：无。
 */
package com.yuedong.user.domain.vo;

import lombok.AllArgsConstructor;
import lombok.Data;
import lombok.NoArgsConstructor;

/**
 * 头像上传结果。
 * 字段：avatar 完整可访问 URL。
 */
@Data
@NoArgsConstructor
@AllArgsConstructor
public class AvatarVO {
    private String avatar;
}
