/**
 * 文件说明：当前用户接口（controller 层）。
 * 职责：返回登录用户自身的资料。
 * 被谁调用：前端经网关 GET /api/user/me 访问。
 * 依赖：UserService；登录态由网关解析 JWT 后通过 X-User-Id 请求头透传。
 */
package com.yuedong.user.controller;

import com.yuedong.common.domain.R;
import com.yuedong.user.domain.vo.UserVO;
import com.yuedong.user.service.UserService;
import lombok.RequiredArgsConstructor;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

/**
 * 用户信息控制器。
 * 路径前缀 /user，需要登录态（网关 JwtAuthFilter 校验 Bearer token）。
 */
@RestController
@RequestMapping("/user")
@RequiredArgsConstructor
public class UserController {

    private final UserService userService;

    /**
     * 查询当前登录用户信息。
     * HTTP：GET /user/me（对外 /api/user/me），需携带 Authorization: Bearer &lt;token&gt;。
     * 返回 R&lt;UserVO&gt;，不含密码；未登录或用户被删除时抛业务异常。
     */
    @GetMapping("/me")
    public R<UserVO> me() {
        return R.ok(userService.me());
    }
}
