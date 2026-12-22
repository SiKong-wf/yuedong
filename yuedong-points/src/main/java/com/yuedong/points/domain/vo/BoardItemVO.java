/*
 * 榜单行 VO。
 * 职责：单个用户的榜单条目，供前端直接渲染排名列表。
 * 所属层：vo。
 * 被谁调用：BoardService#query 组装，经 BoardController 返回。
 * 依赖：无（纯展示对象）。
 */
package com.yuedong.points.domain.vo;

import com.fasterxml.jackson.databind.annotation.JsonSerialize;
import com.fasterxml.jackson.databind.ser.std.ToStringSerializer;
import lombok.Data;

/** {@code rank} 从 1 起；用户服务不可用时 {@code nickname} 回退为「用户{id}」，{@code avatar} 可能为 null。 */
@Data
public class BoardItemVO {
    private Integer rank;
    @JsonSerialize(using = ToStringSerializer.class)
    private Long userId;
    private String nickname;
    private String avatar;
    private Integer points;
}
