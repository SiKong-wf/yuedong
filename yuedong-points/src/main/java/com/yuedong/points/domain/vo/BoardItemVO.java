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

/**
 * 赛季总榜单行。
 *
 * <p>字段说明：rank 名次（1 起）；userId 用户 id；nickname 昵称（用户服务不可用时为「用户{id}」）；
 * avatar 头像地址（可能为 null）；points 赛季累计积分。
 */
@Data
public class BoardItemVO {
    private Integer rank;
    @JsonSerialize(using = ToStringSerializer.class)
    private Long userId;
    private String nickname;
    private String avatar;
    private Integer points;
}
