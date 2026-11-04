package com.yuedong.user.controller;

import com.yuedong.api.dto.UserBriefDTO;
import com.yuedong.user.service.UserService;
import lombok.RequiredArgsConstructor;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.util.List;

@RestController
@RequestMapping("/internal/users")
@RequiredArgsConstructor
public class InternalUserController {

    private final UserService userService;

    @GetMapping
    public List<UserBriefDTO> listByIds(@RequestParam("ids") List<Long> ids) {
        // 内部 Feign 接口直接返回裸数据，避免消费端再拆一层 R<T>
        return userService.listByIds(ids);
    }
}
