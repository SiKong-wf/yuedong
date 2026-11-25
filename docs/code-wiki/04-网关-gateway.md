# 04 · 网关 gateway

## 1. 模块定位

`yuedong-gateway` 是整个系统的**唯一对外入口**（8080），基于 Spring Cloud Gateway（WebFlux）：

- 路由转发（显式路由表，`lb://` 走 Nacos 负载均衡）；
- JWT 校验与管理员角色校验；
- 基于 Redis 的固定窗口限流；
- 清理客户端伪造的身份头，并注入可信身份头；
- 全局 CORS。

代码位置：`yuedong-gateway/src/main/java/com/yuedong/gateway/`。

## 2. 类清单

| 类 | 路径 | 职责 |
|---|---|---|
| `GatewayApplication` | `GatewayApplication.java` | 启动类 |
| `JwtProperties` | `config/JwtProperties.java` | 绑定 `yuedong.jwt.secret` |
| `JwtAuthFilter` | `filter/JwtAuthFilter.java` | 全局过滤器，order=-100，JWT/角色/身份头 |
| `RateLimitFilter` | `filter/RateLimitFilter.java` | 全局过滤器，order=-200，Redis 限流 |

## 3. 过滤器执行顺序

```text
请求
 ├─ RateLimitFilter (order -200)
 │    /actuator 直接放过
 │    登录接口 5 次/分钟，其他 120 次/分钟（按客户端 IP）
 │    Redis 异常 fail-open
 ├─ JwtAuthFilter (order -100)
 │    公开路径：无 token 也放行
 │    受保护路径：必须 Bearer token，否则 401
 │    /api/admin/**：role 必须为 ADMIN，否则 403
 │    删除客户端 X-User-Id/X-Username/X-User-Role
 │    写入 JWT 解析出的身份头
 └─ 路由转发（StripPrefix=1）
```

## 4. 公开路径

`JwtAuthFilter.isPublic(path, method)` 判定：

| 路径 | 方法 | 说明 |
|---|---|---|
| `/api/auth/login`、`/api/auth/register` | POST | 登录注册 |
| `/api/sport/types`、`/api/sport/rules` | GET | 运动字典/规则 |
| `/api/products/**` | GET | 商品浏览 |
| `/api/boards/**` | GET | 榜单游客可看 |
| `/actuator/health*` | * | 健康检查 |

> 公开路径仍会走限流；如果带了有效 token，也会照常注入身份头（榜单因此能返回「我的排名」）。

## 5. 路由表

配置位置：`yuedong-gateway/src/main/resources/application.yml`。

| 路由 id | 断言路径 | 目标 | 过滤器 |
|---|---|---|---|
| yuedong-user | `/api/auth/**`、`/api/user/**` | `lb://yuedong-user` | `StripPrefix=1` |
| yuedong-sport | `/api/sport/**`、`/api/admin/sport/**`、`/api/admin/records/**` | `lb://yuedong-sport` | `StripPrefix=1` |
| yuedong-points | `/api/points/**`、`/api/sign-records/**`、`/api/boards/**`、`/api/admin/points/**`、`/api/admin/seasons/**` | `lb://yuedong-points` | `StripPrefix=1` |
| yuedong-product | `/api/products/**`、`/api/user-coupons/**`、`/api/orders/**`、`/api/admin/products/**`、`/api/admin/coupons/**` | `lb://yuedong-product` | `StripPrefix=1` |
| yuedong-agent | `/agent/**` | `http://127.0.0.1:8090` | 无 StripPrefix |

注意：

- `discovery.locator.enabled=false`，只使用显式路由，避免内部接口被自动暴露。
- Agent 路由**固定指向本机 8090**，不经过 Nacos；Agent 自身路由以 `/agent` 为前缀，因此不能 StripPrefix。
- 业务服务内部路径是去掉 `/api` 后的路径（例如 `POST /api/orders` → `POST /orders`）。

## 6. 限流实现

`RateLimitFilter`：

- key：`yuedong:rate:login:{ip}` 或 `yuedong:rate:api:{ip}`；
- `INCR` 后首次（count==1）设置 1 分钟过期，形成固定窗口；
- 超过限额返回 HTTP 429 + `{"code":42900,"msg":"请求过于频繁，请稍后再试","data":null}`；
- Redis 异常时 `onErrorResume` 放行（fail-open），避免限流组件故障拖垮网关；
- 开关：`yuedong.rate-limit.enabled`（默认 true）。

## 7. 鉴权失败响应

`JwtAuthFilter.write(...)` 直接写 JSON（字段与 `R` 对齐）：

| 场景 | HTTP | code | msg |
|---|---|---|---|
| 受保护路径缺少 Bearer token | 401 | 401 | 未登录或 token 缺失 |
| token 非法/过期 | 401 | 401 | 登录状态已失效 |
| 非管理员访问 `/api/admin/**` | 403 | 403 | 无管理员权限 |

## 8. 配置项

| 配置 | 默认 | 说明 |
|---|---|---|
| `server.port` | 8080 | 网关端口 |
| `spring.data.redis.host/port/password` | 127.0.0.1:6379 | 限流计数器 |
| `spring.cloud.nacos.discovery.server-addr` | 127.0.0.1:8848 | 服务发现 |
| `yuedong.jwt.secret` | 空（local 有开发值） | 必须与 user 一致 |
| `yuedong.rate-limit.enabled` | true | 限流开关 |
| `management.endpoints.web.exposure.include` | health,info | 仅暴露健康检查 |
| `globalcors` | `*` | 开发期放开，生产需收紧 |

## 9. 扩展与排障

新增路由：

```yaml
- id: yuedong-xxx
  uri: lb://yuedong-xxx
  predicates:
    - Path=/api/xxx/**
  filters:
    - StripPrefix=1
```

排障要点：

| 现象 | 排查 |
|---|---|
| 401 | token 是否过期、secret 是否与 user 一致、是否走了网关 |
| 403 | token 中 role 是否为 ADMIN；路径是否以 `/api/admin/` 开头 |
| 404 | 路由断言是否覆盖该路径；下游实际路径是否去掉了 `/api` |
| 429 | Redis 中 `yuedong:rate:*` 计数；确认是否登录接口高频调用 |
| 503 | 下游是否注册到 Nacos；`lb://` 是否没有实例 |
| Agent 502/503 | 8090 是否启动；`/agent/**` 是否被误 StripPrefix |
