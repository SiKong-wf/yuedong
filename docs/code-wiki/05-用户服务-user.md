# 05 · 用户服务 user

## 1. 模块定位

`yuedong-user`（8081）负责账号与认证：

- 登录（校验密码、签发 JWT）；
- 注册（BCrypt 加密、默认 USER 角色）；
- 当前登录用户资料；
- 供其他服务调用的内部批量用户查询。

数据库：`yuedong_user`，表 `yd_user`。

## 2. 代码结构

```text
yuedong-user/src/main/java/com/yuedong/user/
├── UserApplication.java
├── config/JwtProperties.java
├── controller/
│   ├── AuthController.java          # /auth/login、/auth/register
│   ├── UserController.java          # /user/me
│   └── InternalUserController.java  # /internal/users
├── service/UserService.java
├── mapper/UserMapper.java
└── domain/{dto,entity,vo}/
```

## 3. 领域模型 `yd_user`

| 字段 | 说明 |
|---|---|
| id | 雪花 ID（MyBatis-Plus `assign_id`） |
| username | 登录名，`uk_username` 唯一 |
| password | BCrypt 哈希，不返回前端 |
| nickname | 昵称，缺省回退用户名 |
| avatar | 头像 |
| role | `USER` / `ADMIN` |
| status | 1 启用 / 其他禁用 |
| create_time / update_time | 时间戳 |

## 4. UserService 方法

| 方法 | 说明 | 关键点 |
|---|---|---|
| `login(LoginDTO)` | 校验用户名/状态/BCrypt 密码，签发 JWT | 用户不存在/禁用/密码错统一提示「用户名或密码错误」 |
| `register(RegisterDTO)` | 查重后创建 USER 用户 | 事务内查重；并发由唯一索引兜底 |
| `me()` | 读取 `UserContext.getUserId()` 查询用户 | 未登录 401 |
| `listByIds(List<Long>)` | 内部批量查询用户摘要 | 空入参直接返回空列表 |

`toVO` 只拷贝 `id/username/nickname/avatar/role`，**不拷贝 password**。

## 5. 接口

### 5.1 对外（经网关）

| 方法 | 路径 | 鉴权 | 说明 |
|---|---|---|---|
| POST | `/api/auth/login` | 公开 | 返回 `{token, user}` |
| POST | `/api/auth/register` | 公开 | 返回用户信息 |
| GET | `/api/user/me` | 需登录 | 当前用户信息 |

### 5.2 内部

| 方法 | 路径 | 鉴权 | 说明 |
|---|---|---|---|
| GET | `/internal/users?ids=1,2` | `X-Internal-Token` | 返回 `List<UserBriefDTO>` |

内部接口直接返回裸 List（不包 `R`），且网关没有暴露 `/internal/**`。

## 6. 配置

| 配置 | 说明 |
|---|---|
| `server.port` | 8081 |
| `spring.datasource.url` | `jdbc:mysql://.../yuedong_user?...serverTimezone=Asia/Shanghai` |
| `spring.cloud.nacos.discovery.server-addr` | Nacos 地址 |
| `yuedong.jwt.secret` | 与网关一致 |
| `yuedong.internal.token` | 内部接口令牌 |
| token 有效期 | `JwtProperties.expireMinutes` 代码默认 10080（7 天）；yml 中 `yuedong.internal.expire-minutes` 当前未被绑定，以代码默认/显式配置 `yuedong.jwt.expire-minutes` 为准 |

## 7. 登录流程

```text
POST /api/auth/login {username,password}
  -> UserService.login
       lambdaQuery().eq(username).one()
       校验 status == 1
       passwordEncoder.matches(raw, hash)
       JwtUtils.createToken(secret, expireMinutes, id, username, role)
  -> LoginVO { token, user: UserVO }
```

## 8. 注意事项

- 自助注册一律 `USER`，管理员只能后台分配。
- 并发注册仍可能同时通过查重，最终由 `uk_username` 唯一索引兜底；当前未捕获 `DuplicateKeyException`，冲突会落到全局 500。
- 密码只保存 BCrypt 哈希；任何 VO 都不应包含 password。
- `me()` 依赖网关注入的 `X-User-Id`，直接访问 8081 无法获取登录态。
