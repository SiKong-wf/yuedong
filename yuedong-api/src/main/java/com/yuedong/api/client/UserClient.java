/*
 * 文件说明：用户服务 Feign 客户端 UserClient。
 * 所属层：yuedong-api 跨服务调用契约。
 * 被调用方：points 服务 BoardService 批量查询榜单用户信息。
 * 依赖：yuedong-user 服务的内部接口 GET /internal/users，需携带 X-Internal-Token。
 */
package com.yuedong.api.client;

import com.yuedong.api.client.fallback.UserClientFallbackFactory;
import com.yuedong.api.dto.UserBriefDTO;
import org.springframework.cloud.openfeign.FeignClient;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestParam;

import java.util.List;

/**
 * 内部接口直接返回裸 {@link List}（而非统一返回体 R），调用时须传入服务间令牌；
 * 用户服务不可用时由 {@link UserClientFallbackFactory} 降级为空列表。
 */
@FeignClient(name = "yuedong-user", contextId = "userClient",
        fallbackFactory = UserClientFallbackFactory.class)
public interface UserClient {

    /**
     * 批量查询用户简要信息；缺失用户会被略过（返回条数可能少于入参），降级时返回空列表。
     *
     * @param internalToken 服务间内部令牌（对应 {@code yuedong.internal.token} 配置）
     */
    @GetMapping("/internal/users")
    List<UserBriefDTO> listByIds(@RequestParam("ids") List<Long> ids,
                                 @RequestHeader("X-Internal-Token") String internalToken);
}
