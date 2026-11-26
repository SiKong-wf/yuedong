# 03 · 公共模块 common 与 api

## 1. 模块定位

| 模块 | 定位 | 依赖方 |
|---|---|---|
| `yuedong-common` | 统一响应体、异常体系、JWT 工具、用户上下文、分页模型 | 网关 + 四个业务服务 |
| `yuedong-api` | 服务间调用契约：Feign 客户端、共享 DTO、MQ 事件 | user / sport / points / product |

两个模块都不含 Spring Boot 启动类，只作为依赖库被引入。

## 2. yuedong-common

### 2.1 类清单

| 类 | 路径 | 职责 |
|---|---|---|
| `R<T>` | `com/yuedong/common/domain/R.java` | 统一响应 `{code,msg,data}`，`ok/error` 工厂 |
| `PageQuery` | `com/yuedong/common/domain/PageQuery.java` | 分页入参基类（pageNo/pageSize，含兜底与上限 100） |
| `PageDTO<T>` | `com/yuedong/common/domain/PageDTO.java` | 分页出参 `{total,pages,list}`，`of/empty` |
| `BizException` | `com/yuedong/common/exception/BizException.java` | 携带错误码的业务异常 |
| `ErrorCode` | `com/yuedong/common/exception/ErrorCode.java` | 错误码常量 |
| `GlobalExceptionHandler` | `com/yuedong/common/exception/GlobalExceptionHandler.java` | Controller 异常统一转 `R` |
| `JwtUtils` | `com/yuedong/common/util/JwtUtils.java` | HS256 签发/解析 JWT |
| `UserContext` | `com/yuedong/common/context/UserContext.java` | ThreadLocal 保存当前用户 |
| `UserContextFilter` | `com/yuedong/common/context/UserContextFilter.java` | 从请求头写入并清理上下文 |

### 2.2 统一响应 `R<T>`

```java
R.ok(data)      // {code:200, msg:"OK", data:...}
R.ok()          // {code:200, msg:"OK", data:null}
R.error(code, msg)
```

约定：**HTTP 状态码通常仍是 200**，前端按 `code` 判断业务成败；只有网关的鉴权/限流失败才同时设置 HTTP 4xx。

### 2.3 异常体系

- `BizException(int code, String message)` / `BizException(String message)`（默认 400）。
- `GlobalExceptionHandler` 处理顺序：
  1. `BizException` → 原错误码；
  2. `MethodArgumentNotValidException` → 400 + 第一条字段错误；
  3. `IllegalArgumentException` → 400；
  4. 其他 `Exception` → 500（记录堆栈，不向前端泄露细节）。

错误码段：

| 段 | 示例 | 含义 |
|---|---|---|
| 400 / 401 / 403 / 404 / 409 / 429 | 标准 HTTP 语义 | 通用 |
| 40001 ~ 40005 | 记录重复、数据非法、日上限、状态非法、重复签到 | 运动/积分 |
| 40401 ~ 40404 | 用户/赛季/商品/优惠券不存在 | 资源不存在 |
| 42900 | 网关限流 | 请求过于频繁 |

### 2.4 JWT

```java
JwtUtils.createToken(secret, expireMinutes, userId, username, role)
JwtUtils.parseToken(secret, token) // 返回 Claims
```

- subject = userId；自定义 claim：`username`、`role`。
- 签发：`yuedong-user`；校验：`yuedong-gateway`；两侧密钥必须一致。
- 生产通过 `YUDONG_JWT_SECRET` 注入，本地 `application-local.yml` 有开发默认值。

### 2.5 用户上下文

`UserContextFilter`（Servlet 过滤器）读取：

```text
X-User-Id / X-Username / X-User-Role
```

- 缺失 `X-User-Id` 时按匿名处理，不写入上下文。
- `finally` 中必须 `UserContext.clear()`，避免 Tomcat 线程复用导致串号。
- 业务服务端口不应直接对外暴露，否则可伪造这些头。

### 2.6 分页模型

- `PageQuery.pageNo()`：null/<1 → 1。
- `PageQuery.pageSize()`：null/<1 → 10，最大 100。
- `PageDTO.of(total, pages, list)` / `PageDTO.empty()`。

## 3. yuedong-api

### 3.1 类清单

| 类型 | 类 | 说明 |
|---|---|---|
| Feign | `UserClient` | 调用 `yuedong-user` 的内部批量用户查询 |
| 降级 | `UserClientFallbackFactory` | 用户服务不可用时返回空列表 |
| DTO | `UserBriefDTO` | `id/username/nickname/avatar` |
| 事件 | `SportRecordCreatedEvent` | 运动记录创建（计分）事件 |
| 事件 | `SportRecordInvalidatedEvent` | 运动记录失效（扣回）事件 |

### 3.2 `UserClient`

```java
@FeignClient(name = "yuedong-user", contextId = "userClient",
             fallbackFactory = UserClientFallbackFactory.class)
public interface UserClient {
    @GetMapping("/internal/users")
    List<UserBriefDTO> listByIds(@RequestParam("ids") List<Long> ids,
                                 @RequestHeader("X-Internal-Token") String internalToken);
}
```

- 调用的是内部接口，返回裸 `List` 而非 `R`，便于反序列化。
- 调用方（积分榜单）从配置读取 `yuedong.internal.token` 并传入。
- 降级返回空列表，榜单会退化为「用户{id}」占位昵称。

### 3.3 MQ 事件字段

`SportRecordCreatedEvent`：

| 字段 | 类型 | 说明 |
|---|---|---|
| eventId | String | 事件唯一标识 |
| recordId | Long | 运动记录 ID（消费端幂等键 `sport:{recordId}`） |
| userId | Long | 用户 ID |
| userSportId | Long | 用户的「我的运动」ID，仅展示用，不参与计分 |
| durationSec | Integer | 运动时长（秒），积分服务据此计分 |
| bizDate | LocalDate | 业务日期（提交当天） |
| occurredAt | LocalDateTime | 事件产生时间 |

事件**不携带**积分与上限：计分公式（每满 10 分钟 1 分）与日上限只存在于积分服务一侧，
运动服务也不回查任何规则表。

`SportRecordInvalidatedEvent`：

| 字段 | 类型 | 说明 |
|---|---|---|
| eventId / recordId / userId | | 同上 |
| bizDate | LocalDate | 原业务日期 |
| reason | String | 作废原因 |
| occurredAt | LocalDateTime | 事件产生时间 |

> 事件字段是**跨服务契约**：改名/删字段会直接影响积分服务的反序列化与幂等逻辑，必须同步升级双方。

## 4. 使用方式

### 4.1 新增业务服务时

1. 在父 `pom.xml` 的 `<modules>` 中注册；
2. 引入 `yuedong-common`（统一响应/异常/上下文）与 `yuedong-api`（如需跨服务调用）；
3. 配置 `spring.application.name`、端口、Nacos、数据源；
4. 在网关 `application.yml` 增加显式路由，并确认是否需要加入公开路径白名单。

### 4.2 新增跨服务接口时

- 内部接口统一放 `/internal/**`，使用 `X-Internal-Token` 校验，且**不经过网关**；
- 返回裸 DTO/List（便于 Feign），不要包 `R`；
- 在 `yuedong-api` 增加 Feign 客户端与 fallback，调用方只依赖接口。

### 4.3 注意事项

- `UserContext` 只在当前线程有效，异步/线程池中不会自动传递；需要时显式传参。
- `R` 的错误码语义与 HTTP 状态码不完全一致，前端必须按 `code` 判断。
- JWT 的 `role` 是权限判断唯一来源，修改角色需要重新签发 token。
