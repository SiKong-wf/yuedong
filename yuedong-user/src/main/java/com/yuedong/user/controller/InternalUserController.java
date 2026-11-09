/**
 * 文件说明：内部用户查询接口（controller 层，仅供服务间调用）。
 * 职责：按用户 id 批量返回用户摘要，供积分、商城等服务的 Feign 客户端使用。
 * 被谁调用：yuedong-api 中的 UserClient（OpenFeign），当前由积分服务的榜单逻辑使用；网关未暴露 /internal 路径。
 * 依赖：UserService、配置项 yuedong.internal.token。
 */
package com.yuedong.user.controller;

import com.yuedong.api.dto.UserBriefDTO;
import com.yuedong.common.exception.BizException;
import com.yuedong.common.exception.ErrorCode;
import com.yuedong.user.service.UserService;
import lombok.RequiredArgsConstructor;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.util.List;

/**
 * 内部用户接口。
 * 路径前缀 /internal/users，不经过网关鉴权，因此用共享 token 做最简单的调用方校验；
 * 返回值直接是 List，不再包一层 R，便于 Feign 反序列化。
 */
@RestController
@RequestMapping("/internal/users")
@RequiredArgsConstructor
public class InternalUserController {

    private final UserService userService;

    /** 内部调用令牌，未配置时视为拒绝所有内部调用。 */
    @Value("${yuedong.internal.token:}")
    private String internalToken;

    /**
     * 按 id 批量查询用户摘要。
     * HTTP：GET /internal/users?ids=1,2，请求头 X-Internal-Token 必填。
     * 异常：token 缺失或不匹配时返回 403。
     */
    @GetMapping
    public List<UserBriefDTO> listByIds(@RequestParam("ids") List<Long> ids,
                                        @RequestHeader(value = "X-Internal-Token", required = false) String token) {
        // 内部 Feign 接口只允许服务间调用，简单 token 防止直接访问端口
        if (internalToken == null || internalToken.isBlank() || !internalToken.equals(token)) {
            throw new BizException(ErrorCode.FORBIDDEN, "无权访问内部接口");
        }
        // 内部接口直接返回裸数据，避免消费端再拆一层 R<T>
        return userService.listByIds(ids);
    }
}
