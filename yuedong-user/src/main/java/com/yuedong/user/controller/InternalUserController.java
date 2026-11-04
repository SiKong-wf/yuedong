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

@RestController
@RequestMapping("/internal/users")
@RequiredArgsConstructor
public class InternalUserController {

    private final UserService userService;

    @Value("${yuedong.internal.token:}")
    private String internalToken;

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
