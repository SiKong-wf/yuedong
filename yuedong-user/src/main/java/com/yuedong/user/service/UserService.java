/**
 * 文件说明：用户业务服务（service 层）。
 * 职责：登录校验与 JWT 签发、注册、个人资料维护、头像上传、管理端用户管理、内部批量查询。
 * 被谁调用：AuthController、UserController、AdminUserController、InternalUserController。
 * 依赖：UserMapper（经 ServiceImpl 复用通用 CRUD）、PasswordEncoder（BCrypt）、
 * JwtProperties/JwtUtils、OssStorageService；当前登录人身份由网关解析 JWT 后经请求头透传，
 * 本类通过 UserContext 读取。
 */
package com.yuedong.user.service;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.baomidou.mybatisplus.extension.service.impl.ServiceImpl;
import com.yuedong.api.dto.UserBriefDTO;
import com.yuedong.common.context.UserContext;
import com.yuedong.common.domain.PageDTO;
import com.yuedong.common.exception.BizException;
import com.yuedong.common.exception.ErrorCode;
import com.yuedong.common.util.JwtUtils;
import com.yuedong.user.config.JwtProperties;
import com.yuedong.user.domain.dto.AdminUserPageQuery;
import com.yuedong.user.domain.dto.ChangePasswordDTO;
import com.yuedong.user.domain.dto.LoginDTO;
import com.yuedong.user.domain.dto.RegisterDTO;
import com.yuedong.user.domain.dto.UpdateProfileDTO;
import com.yuedong.user.domain.dto.UpdateRoleDTO;
import com.yuedong.user.domain.dto.UpdateStatusDTO;
import com.yuedong.user.domain.entity.User;
import com.yuedong.user.domain.vo.AdminUserVO;
import com.yuedong.user.domain.vo.AvatarVO;
import com.yuedong.user.domain.vo.LoginVO;
import com.yuedong.user.domain.vo.UserVO;
import com.yuedong.user.mapper.UserMapper;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.security.crypto.password.PasswordEncoder;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.transaction.support.TransactionSynchronization;
import org.springframework.transaction.support.TransactionSynchronizationManager;
import org.springframework.util.StringUtils;
import org.springframework.web.multipart.MultipartFile;

import java.time.Duration;
import java.util.Collections;
import java.util.List;
import java.util.Locale;

/**
 * 用户服务。
 * 表对应 yd_user，主键为雪花 id；本类继承 ServiceImpl 仅为复用单表 CRUD，
 * 对外暴露的业务方法都围绕“账号 + 登录态”展开。
 */
@Slf4j
@Service
public class UserService extends ServiceImpl<UserMapper, User> {

    private final PasswordEncoder passwordEncoder;
    private final JwtProperties jwtProperties;
    private final OssStorageService ossStorageService;
    private final StringRedisTemplate redisTemplate;
    private final LoginAttemptService loginAttemptService;

    public UserService(PasswordEncoder passwordEncoder,
                       JwtProperties jwtProperties,
                       OssStorageService ossStorageService) {
        this(passwordEncoder, jwtProperties, ossStorageService, null, null);
    }

    public UserService(PasswordEncoder passwordEncoder,
                       JwtProperties jwtProperties,
                       OssStorageService ossStorageService,
                       StringRedisTemplate redisTemplate) {
        this(passwordEncoder, jwtProperties, ossStorageService, redisTemplate, null);
    }

    @Autowired
    public UserService(PasswordEncoder passwordEncoder,
                       JwtProperties jwtProperties,
                       OssStorageService ossStorageService,
                       @Autowired(required = false) StringRedisTemplate redisTemplate,
                       @Autowired(required = false) LoginAttemptService loginAttemptService) {
        this.passwordEncoder = passwordEncoder;
        this.jwtProperties = jwtProperties;
        this.ossStorageService = ossStorageService;
        this.redisTemplate = redisTemplate;
        this.loginAttemptService = loginAttemptService;
    }

    /**
     * 登录：先校验账号是否因连续输错密码被临时锁定，再查询用户并校验启用状态与 BCrypt 密码。
     * 用户不存在、被禁用、密码错误统一计入失败次数并返回相同错误语义，避免暴露账号是否存在；
     * 登录成功后清零历史失败计数并签发 JWT。
     */
    public LoginVO login(LoginDTO dto) {
        if (loginAttemptService != null) {
            loginAttemptService.checkLocked(dto.getUsername());
        }
        User user = lambdaQuery()
                .eq(User::getUsername, dto.getUsername())
                .one();
        // 状态非 1（禁用）与密码不匹配走同一分支，统一记账并返回相同错误语义
        if (user == null || user.getStatus() == null || user.getStatus() != 1
                || !passwordEncoder.matches(dto.getPassword(), user.getPassword())) {
            if (loginAttemptService != null) {
                LoginAttemptService.FailureResult failure = loginAttemptService.recordFailure(dto.getUsername());
                if (failure.tracked()) {
                    if (failure.locked()) {
                        throw new BizException(
                                ErrorCode.SERVER_BUSY,
                                "密码连续错误次数过多，账号已临时锁定 " + failure.lockMinutes() + " 分钟，请稍后再试");
                    }
                    throw new BizException(
                            ErrorCode.UNAUTHORIZED,
                            "用户名或密码错误，还可以尝试 " + failure.remainingAttempts() + " 次");
                }
            }
            throw new BizException(ErrorCode.UNAUTHORIZED, "用户名或密码错误");
        }
        if (loginAttemptService != null) {
            loginAttemptService.clearFailures(dto.getUsername());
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
     * 最终由 yd_user.uk_username 唯一索引兜底，捕获 DuplicateKeyException 后返回 409。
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
        try {
            save(user);
        } catch (DuplicateKeyException e) {
            // 并发注册同时通过上面的查重时，由唯一索引兜底，统一按“用户名已存在”返回
            throw new BizException(ErrorCode.CONFLICT, "用户名已存在");
        }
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
     * 修改当前登录用户的昵称。
     * 昵称去掉首尾空白后必须非空，避免被改成空白名。
     */
    @Transactional
    public UserVO updateProfile(UpdateProfileDTO dto) {
        Long userId = requireUserId();
        User user = requireUser(userId);
        if (!StringUtils.hasText(dto.getNickname())) {
            throw new BizException("昵称不能为空");
        }
        String nickname = dto.getNickname().trim();
        lambdaUpdate()
                .set(User::getNickname, nickname)
                .eq(User::getId, userId)
                .update();
        user.setNickname(nickname);
        return toVO(user);
    }

    /**
     * 上传并更新当前用户头像：先传 OSS 再更新库，最后尽力清理旧头像。
     * 更新失败时新对象会成为孤儿文件，但不影响用户资料一致性。
     */
    public AvatarVO uploadAvatar(MultipartFile file) {
        Long userId = requireUserId();
        User user = requireUser(userId);
        String oldAvatar = user.getAvatar();
        String avatarUrl = ossStorageService.uploadAvatar(file);
        lambdaUpdate()
                .set(User::getAvatar, avatarUrl)
                .eq(User::getId, userId)
                .update();
        ossStorageService.deleteByUrl(oldAvatar);
        return new AvatarVO(avatarUrl);
    }

    /**
     * 修改当前登录用户密码：校验旧密码后，新密码 BCrypt 加密落库，并在事务提交后吊销历史 JWT。
     */
    @Transactional
    public void changePassword(ChangePasswordDTO dto) {
        Long userId = requireUserId();
        User user = requireUser(userId);
        if (!passwordEncoder.matches(dto.getOldPassword(), user.getPassword())) {
            throw new BizException("旧密码不正确");
        }
        lambdaUpdate()
                .set(User::getPassword, passwordEncoder.encode(dto.getNewPassword()))
                .eq(User::getId, userId)
                .update();
        revokeTokensAfterCommit(userId, System.currentTimeMillis() + 1L);
    }

    /**
     * 管理端用户分页：支持用户名/昵称模糊搜索、角色与状态过滤，按注册时间倒序。
     */
    public PageDTO<AdminUserVO> pageAdminUsers(AdminUserPageQuery query) {
        Page<User> page = new Page<>(query.pageNo(), query.pageSize());
        String keyword = query.getKeyword();
        lambdaQuery()
                .and(StringUtils.hasText(keyword),
                        w -> w.like(User::getUsername, keyword).or().like(User::getNickname, keyword))
                .eq(StringUtils.hasText(query.getRole()), User::getRole, query.getRole())
                .eq(query.getStatus() != null, User::getStatus, query.getStatus())
                .orderByDesc(User::getCreateTime)
                .page(page);
        List<AdminUserVO> list = page.getRecords().stream()
                .map(this::toAdminVO)
                .toList();
        return PageDTO.of(page.getTotal(), page.getPages(), list);
    }

    /**
     * 管理端修改用户状态。
     * 约束：仅允许 0/1；管理员不能禁用自己的账号，避免把自己锁在系统外；禁用时立即吊销存量 JWT。
     */
    @Transactional
    public void updateStatus(Long id, UpdateStatusDTO dto) {
        Integer status = dto.getStatus();
        if (status == null || (status != 0 && status != 1)) {
            throw new BizException(ErrorCode.BAD_REQUEST, "状态值不合法");
        }
        Long currentUserId = requireUserId();
        if (status == 0 && currentUserId.equals(id)) {
            throw new BizException(ErrorCode.BAD_REQUEST, "不能禁用自己的账号");
        }
        requireUser(id);
        lambdaUpdate()
                .set(User::getStatus, status)
                .eq(User::getId, id)
                .update();
        // 禁用期间置为 MAX_VALUE 拒绝一切已签发 token；重新启用时置为当前时刻，旧 token 仍不可复用但新登录可正常通行
        long invalidAfter = status == 0 ? Long.MAX_VALUE : System.currentTimeMillis();
        revokeTokensAfterCommit(id, invalidAfter);
    }

    /**
     * 管理端修改用户角色。
     * 约束：仅允许 USER/ADMIN；管理员不能把自己降级为普通用户；角色变更后吊销旧角色 JWT 迫使重新登录。
     */
    @Transactional
    public void updateRole(Long id, UpdateRoleDTO dto) {
        String role = dto.getRole() == null ? "" : dto.getRole().trim().toUpperCase(Locale.ROOT);
        if (!"USER".equals(role) && !"ADMIN".equals(role)) {
            throw new BizException(ErrorCode.BAD_REQUEST, "角色值不合法");
        }
        Long currentUserId = requireUserId();
        if ("USER".equals(role) && currentUserId.equals(id)) {
            throw new BizException(ErrorCode.BAD_REQUEST, "不能降级自己的角色");
        }
        requireUser(id);
        lambdaUpdate()
                .set(User::getRole, role)
                .eq(User::getId, id)
                .update();
        revokeTokensAfterCommit(id, System.currentTimeMillis() + 1L);
    }

    /**
     * 在数据库事务提交后向 Redis 写入该用户的 token 吊销水位线，TTL 对齐 JWT 最大有效期。
     */
    private void revokeTokensAfterCommit(Long userId, long invalidAfterMillis) {
        if (redisTemplate == null || userId == null) {
            return;
        }
        Runnable action = () -> {
            long ttlMinutes = jwtProperties.getExpireMinutes() > 0 ? jwtProperties.getExpireMinutes() : 10080L;
            String key = JwtUtils.INVALID_AFTER_KEY_PREFIX + userId;
            try {
                redisTemplate.opsForValue().set(key, String.valueOf(invalidAfterMillis), Duration.ofMinutes(ttlMinutes));
            } catch (Exception e) {
                log.warn("写入用户 JWT 吊销水位线失败，userId={}", userId, e);
            }
        };
        if (TransactionSynchronizationManager.isSynchronizationActive()) {
            TransactionSynchronizationManager.registerSynchronization(new TransactionSynchronization() {
                @Override
                public void afterCommit() {
                    action.run();
                }
            });
        } else {
            action.run();
        }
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
     * 当前登录用户 id，未登录直接拒绝。
     */
    private Long requireUserId() {
        Long userId = UserContext.getUserId();
        if (userId == null) {
            throw new BizException(ErrorCode.UNAUTHORIZED, "未登录");
        }
        return userId;
    }

    /**
     * 按 id 查询用户，不存在时返回 40401。
     */
    private User requireUser(Long userId) {
        User user = getById(userId);
        if (user == null) {
            throw new BizException(ErrorCode.USER_NOT_FOUND, "用户不存在");
        }
        return user;
    }

    /**
     * 实体转管理端视图对象，刻意不拷贝 password。
     */
    private AdminUserVO toAdminVO(User user) {
        AdminUserVO vo = new AdminUserVO();
        vo.setId(user.getId());
        vo.setUsername(user.getUsername());
        vo.setNickname(user.getNickname());
        vo.setAvatar(user.getAvatar());
        vo.setRole(user.getRole());
        vo.setStatus(user.getStatus());
        vo.setCreateTime(user.getCreateTime());
        return vo;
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
