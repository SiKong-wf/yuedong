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
 * 不经过网关鉴权，因此通过共享 X-Internal-Token 做调用方校验；
 * 直接返回裸 List 而非 R&lt;T&gt;，便于 Feign 反序列化。
 */
@RestController
@RequestMapping("/internal/users")
@RequiredArgsConstructor
public class InternalUserController {

    private final UserService userService;

    /** 内部调用令牌，未配置时视为拒绝所有内部调用。 */
    @Value("${yuedong.internal.token:}")
    private String internalToken;

    @GetMapping
    public List<UserBriefDTO> listByIds(@RequestParam("ids") List<Long> ids,
                                        @RequestHeader(value = "X-Internal-Token", required = false) String token) {
        if (internalToken == null || internalToken.isBlank() || !internalToken.equals(token)) {
            throw new BizException(ErrorCode.FORBIDDEN, "无权访问内部接口");
        }
        return userService.listByIds(ids);
    }
}
