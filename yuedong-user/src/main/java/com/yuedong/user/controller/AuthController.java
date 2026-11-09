/**
 * 文件说明：认证接口控制器（controller 层）。
 * 职责：对外提供登录、注册两个 HTTP 接口，参数校验后委托 UserService。
 * 被谁调用：前端经网关 /api/auth/login、/api/auth/register 访问（网关 StripPrefix=1 后到达本类）。
 * 依赖：UserService。
 * 鉴权说明：这两个路径在网关白名单内，允许匿名访问；本类自身不做权限校验。
 */
package com.yuedong.user.controller;

import com.yuedong.common.domain.R;
import com.yuedong.user.domain.dto.LoginDTO;
import com.yuedong.user.domain.dto.RegisterDTO;
import com.yuedong.user.domain.vo.LoginVO;
import com.yuedong.user.domain.vo.UserVO;
import com.yuedong.user.service.UserService;
import jakarta.validation.Valid;
import lombok.RequiredArgsConstructor;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

/**
 * 认证控制器。
 * 路径前缀 /auth，返回体统一为 R&lt;T&gt;：code/msg/data，成功码 200。
 */
@RestController
@RequestMapping("/auth")
@RequiredArgsConstructor
public class AuthController {

    private final UserService userService;

    /**
     * 用户登录。
     * HTTP：POST /auth/login（对外 /api/auth/login），匿名可访问。
     * 请求体为用户名、密码；返回 token 与用户信息。
     */
    @PostMapping("/login")
    public R<LoginVO> login(@Valid @RequestBody LoginDTO dto) {
        return R.ok(userService.login(dto));
    }

    /**
     * 用户注册。
     * HTTP：POST /auth/register（对外 /api/auth/register），匿名可访问。
     * 返回注册成功的用户信息，不含密码。
     */
    @PostMapping("/register")
    public R<UserVO> register(@Valid @RequestBody RegisterDTO dto) {
        return R.ok(userService.register(dto));
    }
}
