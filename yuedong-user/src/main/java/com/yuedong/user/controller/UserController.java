/**
 * 文件说明：当前用户接口（controller 层）。
 * 职责：返回登录用户自身的资料，支持修改昵称、上传头像、修改密码。
 * 被谁调用：前端经网关 /api/user/me 访问（网关 StripPrefix=1 后到达本类）。
 * 依赖：UserService；登录态由网关解析 JWT 后通过 X-User-Id 请求头透传。
 */
package com.yuedong.user.controller;

import com.yuedong.common.domain.R;
import com.yuedong.user.domain.dto.ChangePasswordDTO;
import com.yuedong.user.domain.dto.UpdateProfileDTO;
import com.yuedong.user.domain.vo.AvatarVO;
import com.yuedong.user.domain.vo.UserVO;
import com.yuedong.user.service.UserService;
import jakarta.validation.Valid;
import lombok.RequiredArgsConstructor;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PatchMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.multipart.MultipartFile;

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

    /**
     * 修改当前登录用户昵称。
     * HTTP：PATCH /user/me（对外 /api/user/me），请求体 {nickname}，昵称最长 30 字符。
     */
    @PatchMapping("/me")
    public R<UserVO> updateProfile(@Valid @RequestBody UpdateProfileDTO dto) {
        return R.ok(userService.updateProfile(dto));
    }

    /**
     * 上传当前登录用户头像。
     * HTTP：POST /user/me/avatar（对外 /api/user/me/avatar），multipart 字段名 file。
     * 返回上传后的完整访问 URL。
     */
    @PostMapping("/me/avatar")
    public R<AvatarVO> uploadAvatar(@RequestParam(value = "file", required = false) MultipartFile file) {
        return R.ok(userService.uploadAvatar(file));
    }

    /**
     * 修改当前登录用户密码。
     * HTTP：POST /user/me/password（对外 /api/user/me/password），请求体 {oldPassword, newPassword}。
     */
    @PostMapping("/me/password")
    public R<Void> changePassword(@Valid @RequestBody ChangePasswordDTO dto) {
        userService.changePassword(dto);
        return R.ok();
    }
}
