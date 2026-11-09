/**
 * 文件说明：用户业务服务（service 层）。
 * 职责：登录校验与 JWT 签发、注册、当前用户查询、内部批量查询。
 * 被谁调用：AuthController、UserController、InternalUserController。
 * 依赖：UserMapper（经 ServiceImpl 复用通用 CRUD）、PasswordEncoder（BCrypt）、
 * JwtProperties/JwtUtils；当前登录人身份由网关解析 JWT 后经请求头透传，本类通过 UserContext 读取。
 */
package com.yuedong.user.service;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.baomidou.mybatisplus.extension.service.impl.ServiceImpl;
import com.yuedong.api.dto.UserBriefDTO;
import com.yuedong.common.context.UserContext;
import com.yuedong.common.exception.BizException;
import com.yuedong.common.exception.ErrorCode;
import com.yuedong.common.util.JwtUtils;
import com.yuedong.user.config.JwtProperties;
import com.yuedong.user.domain.dto.LoginDTO;
import com.yuedong.user.domain.dto.RegisterDTO;
import com.yuedong.user.domain.entity.User;
import com.yuedong.user.domain.vo.LoginVO;
import com.yuedong.user.domain.vo.UserVO;
import com.yuedong.user.mapper.UserMapper;
import lombok.RequiredArgsConstructor;
import org.springframework.security.crypto.password.PasswordEncoder;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.util.StringUtils;

import java.util.Collections;
import java.util.List;

/**
 * 用户服务。
 * 表对应 yd_user，主键为雪花 id；本类继承 ServiceImpl 仅为复用单表 CRUD，
 * 对外暴露的业务方法都围绕“账号 + 登录态”展开。
 */
@Service
@RequiredArgsConstructor
public class UserService extends ServiceImpl<UserMapper, User> {

    private final PasswordEncoder passwordEncoder;
    private final JwtProperties jwtProperties;

    /**
     * 登录：按用户名查询用户，校验启用状态与 BCrypt 密码后签发 JWT。
     * 用户不存在、被禁用、密码错误统一返回“用户名或密码错误”，避免暴露账号是否存在。
     * 返回 token 与脱敏用户信息（不含密码）。
     */
    public LoginVO login(LoginDTO dto) {
        User user = lambdaQuery()
                .eq(User::getUsername, dto.getUsername())
                .one();
        // 状态非 1（禁用）与密码不匹配走同一分支，返回相同提示
        if (user == null || user.getStatus() == null || user.getStatus() != 1
                || !passwordEncoder.matches(dto.getPassword(), user.getPassword())) {
            throw new BizException(ErrorCode.UNAUTHORIZED, "用户名或密码错误");
        }
        // token 载荷包含用户 id、用户名与角色，网关据此做权限判断并透传身份头
        String token = JwtUtils.createToken(
                jwtProperties.getSecret(), jwtProperties.getExpireMinutes(),
                user.getId(), user.getUsername(), user.getRole());
        return new LoginVO(token, toVO(user));
    }

    /**
     * 注册：用户名未被占用时创建 USER 角色、启用状态的用户，密码经 BCrypt 加密后存储。
     * 事务边界：查重与插入在同一事务内；并发注册仍可能同时通过查重，
     * 最终由 yd_user.uk_username 唯一索引兜底（当前未捕获 DuplicateKeyException，
     * 并发冲突会落到全局兜底并返回 500）。
     */
    @Transactional
    public UserVO register(RegisterDTO dto) {
        long count = lambdaQuery().eq(User::getUsername, dto.getUsername()).count();
        if (count > 0) {
            throw new BizException(ErrorCode.CONFLICT, "用户名已存在");
        }
        User user = new User();
        user.setUsername(dto.getUsername());
        // 只保存 BCrypt 哈希，明文密码不落库
        user.setPassword(passwordEncoder.encode(dto.getPassword()));
        // 昵称缺省回退为用户名
        user.setNickname(StringUtils.hasText(dto.getNickname()) ? dto.getNickname() : dto.getUsername());
        // 自助注册一律为普通用户，管理员角色只能由后台分配
        user.setRole("USER");
        user.setStatus(1);
        save(user);
        return toVO(user);
    }

    /**
     * 查询当前登录用户信息。
     * 用户 id 取自 UserContext（由网关解析 JWT 后写入的 X-User-Id 请求头）。
     */
    public UserVO me() {
        Long userId = UserContext.getUserId();
        if (userId == null) {
            throw new BizException(ErrorCode.UNAUTHORIZED, "未登录");
        }
        User user = getById(userId);
        if (user == null) {
            throw new BizException(ErrorCode.USER_NOT_FOUND, "用户不存在");
        }
        return toVO(user);
    }

    /**
     * 按 id 批量查询用户摘要，供其他微服务的内部接口使用。
     * 入参为空时直接返回空列表，避免拼出非法的 IN 条件。
     */
    public List<UserBriefDTO> listByIds(List<Long> ids) {
        if (ids == null || ids.isEmpty()) {
            return Collections.emptyList();
        }
        return lambdaQuery()
                .in(User::getId, ids)
                .list()
                .stream()
                .map(u -> new UserBriefDTO(u.getId(), u.getUsername(), u.getNickname(), u.getAvatar()))
                .toList();
    }

    /**
     * 实体转视图对象，刻意不拷贝 password 等敏感字段。
     */
    private UserVO toVO(User user) {
        UserVO vo = new UserVO();
        vo.setId(user.getId());
        vo.setUsername(user.getUsername());
        vo.setNickname(user.getNickname());
        vo.setAvatar(user.getAvatar());
        vo.setRole(user.getRole());
        return vo;
    }
}
