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
 * yuedong-user 服务的 Feign 客户端。
 *
 * <p>contextId 用于区分同一服务的多个 Feign 客户端，fallbackFactory 在用户服务不可用时降级。
 * 调用的是内部接口，返回裸 List 而非统一返回体 R，且必须传入内部 token 做服务间鉴权。</p>
 */
@FeignClient(name = "yuedong-user", contextId = "userClient",
        fallbackFactory = UserClientFallbackFactory.class)
public interface UserClient {

    /**
     * 按用户 ID 批量查询用户简要信息。
     *
     * <p>HTTP：GET /internal/users?ids=...；请求头 X-Internal-Token 由调用方从配置读取后传入。
     * 用户不存在时返回列表可能少于请求的 ID 数量。</p>
     *
     * @param ids           用户 ID 列表
     * @param internalToken 服务间内部令牌，对应 yuedong.internal.token 配置
     * @return 用户简要信息列表，降级时为空列表
     */
    @GetMapping("/internal/users")
    List<UserBriefDTO> listByIds(@RequestParam("ids") List<Long> ids,
                                 @RequestHeader("X-Internal-Token") String internalToken);
}
