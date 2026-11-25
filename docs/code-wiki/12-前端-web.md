# 12 · 前端 yuedong-web

## 1. 技术与定位

- Vue 3（`<script setup>`）+ Vite 5 + Element Plus + Pinia + Vue Router 4 + axios；
- 开发端口 5173，`/api` 与 `/agent` 通过 Vite 代理到网关 8080；
- 所有鉴权、响应解包、401 跳转都在 `request.js` 统一处理；
- AI 教练页使用原生 `fetch` + `ReadableStream` 手工解析 SSE（axios 不适合流式）。

## 2. 目录结构

```text
yuedong-web/
├── index.html
├── vite.config.js          # 端口 5173，代理 /api、/agent -> 127.0.0.1:8080
├── package.json
└── src/
    ├── main.js             # createApp + ElementPlus + Pinia + Router
    ├── App.vue             # 根组件（router-view）
    ├── router.js           # 路由表 + 全局守卫
    ├── request.js          # axios 单例 + 拦截器
    ├── api.js              # 全部接口的具名函数
    ├── store.js            # Pinia auth store
    ├── layouts/MainLayout.vue
    └── views/
        ├── Login.vue
        ├── Dashboard.vue
        ├── SportRecords.vue
        ├── Points.vue
        ├── Board.vue
        ├── Mall.vue
        ├── Orders.vue
        ├── MyCoupons.vue
        ├── Assistant.vue
        ├── AdminRules.vue
        ├── AdminRecords.vue
        ├── AdminProducts.vue
        ├── AdminCoupons.vue
        └── AdminSeasons.vue
```

## 3. 启动与构建

```bash
cd yuedong-web
npm install
npm run dev      # http://127.0.0.1:5173
npm run build    # dist/
```

Vite 代理（开发）：

| 前缀 | 目标 |
|---|---|
| `/api` | `http://127.0.0.1:8080` |
| `/agent` | `http://127.0.0.1:8080` |

> 生产应让静态资源与网关同源，避免 CORS；Agent 的 CORS 只放行本地 5173。

## 4. 路由与权限

| 路径 | 组件 | meta | 说明 |
|---|---|---|---|
| `/login` | Login | — | 已登录访问会被重定向到 `/` |
| `/` | Dashboard | auth | 概览 |
| `/sport` | SportRecords | auth | 运动记录 |
| `/points` | Points | auth | 积分与签到 |
| `/board` | Board | — | 赛季榜（游客可看） |
| `/mall` | Mall | auth | 商城 |
| `/orders` | Orders | auth | 订单 |
| `/coupons` | MyCoupons | auth | 我的优惠券 |
| `/assistant` | Assistant | auth | AI 教练 |
| `/admin/rules` | AdminRules | auth+admin | 积分规则 |
| `/admin/records` | AdminRecords | auth+admin | 记录审核 |
| `/admin/products` | AdminProducts | auth+admin | 商品管理 |
| `/admin/coupons` | AdminCoupons | auth+admin | 优惠券管理 |
| `/admin/seasons` | AdminSeasons | auth+admin | 赛季管理 |

守卫逻辑（`router.beforeEach`）：

```text
to.meta.auth && 无 token -> /login
to.meta.admin && user.role !== 'ADMIN' -> /
to.path === '/login' && 有 token -> /
```

后端仍会在网关对 `/api/admin/**` 做 403 兜底，前端守卫只是体验优化。

## 5. 请求封装（`request.js`）

```js
axios.create({ baseURL: '/api', timeout: 10000 })
```

请求拦截器：

- 从 `localStorage.yuedong_token` 读取 token，写入 `Authorization: Bearer ...`。

响应拦截器：

| 情况 | 行为 |
|---|---|
| `body.code === 200` | 直接返回 `body.data`（页面拿到的就是业务数据） |
| 业务码非 200 | `ElMessage.error(body.msg)` + reject |
| HTTP 401 | 清空 token/user，跳 `/login`（已在登录页则不跳） |
| HTTP 403 | 提示无权限 |
| 其他 | 优先后端 msg，其次 error.message，最后「网络异常」 |

> 注意：网关的 401/403 是 HTTP 状态码；业务服务的错误通常是 HTTP 200 + `code != 200`，两种都要处理。

## 6. API 分组（`api.js`）

| 域 | 函数 |
|---|---|
| 认证 | `login`、`register`、`getMe` |
| 运动 | `getSportTypes`、`createSportRecord`、`getSportRecords`、`getSportRecord`、`deleteSportRecord` |
| 积分 | `getTodayPoints`、`getPointsRecords`、`sign`、`getSignRecords` |
| 榜单 | `getBoard`、`getMyRank`、`getSeasons` |
| 管理-运动 | `getRules`、`saveRule`、`updateRule`、`getAdminRecords`、`auditRecord` |
| 商品 | `getProducts`、`getProduct`、`getProductCategories` |
| 优惠券 | `getAvailableCoupons`、`receiveCoupon`、`getMyCoupons` |
| 订单 | `createOrder`、`payOrder`、`cancelOrder`、`getOrders`、`getOrder` |
| 管理-商品 | `getAdminProducts`、`saveProduct`、`updateProduct`、`changeProductStatus` |
| 管理-优惠券 | `getAdminCoupons`、`saveCoupon`、`issueCoupon`、`pauseCoupon` |
| 管理-赛季 | `getAdminSeasons`、`createSeason`、`closeSeason` |

新增页面时：先在 `api.js` 增加具名函数，再在页面调用，不要在组件里硬编码路径。

## 7. 登录态（`store.js`）

```js
useAuthStore()
state: { token, user }        // 初始化自 localStorage
getters: isLogin, isAdmin
actions: login(form), refreshMe(), logout()
```

存储键（**三个文件必须一致**）：

- `yuedong_token`
- `yuedong_user`（JSON）

## 8. 布局与菜单

`MainLayout.vue`：

- 顶部/侧边菜单：概览、运动、积分、榜单、商城、订单、优惠券、AI 教练；
- `isAdmin` 时显示管理端菜单：积分规则、记录审核、商品管理、优惠券管理、赛季管理；
- 退出登录调用 `auth.logout()` 并跳转 `/login`。

## 9. AI 教练页（`Assistant.vue`）

### 9.1 接口

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/agent/conversations?limit=50` | 会话列表 |
| GET | `/agent/conversations/{id}/messages?limit=100` | 历史消息 |
| PATCH | `/agent/conversations/{id}` | 重命名 |
| DELETE | `/agent/conversations/{id}` | 删除 |
| POST | `/agent/conversations/{id}/archive` | 归档 |
| POST | `/agent/chat/stream` | SSE 对话 |
| GET | `/agent/memories?limit=100` | 长期记忆 |
| POST | `/agent/memories/forget-preview` | 遗忘候选 |
| DELETE | `/agent/memories/{id}` | 删除记忆 |

`agentFetch` 统一带 `Authorization` 与 `X-User-Id`（从 `store.user.id` 读取），并处理 401/错误。

### 9.2 SSE 解析

```text
fetch('/agent/chat/stream', {
  method: 'POST',
  headers: { Authorization, X-User-Id, Content-Type },
  body: { message, conversation_id, client_message_id }
})
reader = response.body.getReader()
decoder = new TextDecoder('utf-8')
累积 buffer，按空行（\r?\n\r?\n）切块
每个块解析 event: 与 data:，JSON.parse 后交给 handleEvent
```

事件处理：

| 事件 | 前端行为 |
|---|---|
| `start` | 新会话时回填 `activeId`，插入用户消息 |
| `route` | 可展示当前路由的 agent 标签 |
| `agent_status` | 展示各专家状态（running/ok/failed） |
| `delta` | 追加到当前助手消息 |
| `done` | 结束 loading，刷新会话标题/列表 |
| `error` | 展示错误；`LEASE_LOST` 提示重试 |

### 9.3 其他交互

- `client_message_id` 用 `crypto.randomUUID()` 生成，重试时复用可触发后端幂等；
- 生成中禁止重复发送（`loading`）；
- 记忆面板支持列出、自然语言遗忘候选、确认删除。

## 10. 页面职责速查

| 页面 | 主要接口 | 说明 |
|---|---|---|
| Dashboard | `getMe`、`getTodayPoints`、`getMyRank` | 概览卡片 |
| SportRecords | 运动类型/记录 CRUD | 提交记录、查看/申诉删除 |
| Points | 今日积分、流水、签到 | 签到日历 |
| Board | 总榜、我的排名、赛季 | 支持游客 |
| Mall | 商品分页/详情/分类 | 领券、下单 |
| Orders | 订单分页/详情/支付/取消 | 模拟支付 |
| MyCoupons | 可领券、我的券 | 领券 |
| Assistant | `/agent/**` | SSE 对话 + 记忆管理 |
| AdminRules | 规则 CRUD | 积分规则 |
| AdminRecords | 记录分页/审核 | action=1/2 |
| AdminProducts | 商品 CRUD/上下架 | — |
| AdminCoupons | 券列表/新建/发放/暂停 | — |
| AdminSeasons | 赛季列表/新建/关闭 | — |

## 11. 开发约定

1. **路径只写在 `api.js`**，组件不拼 URL。
2. **响应已解包**：`await getTodayPoints()` 直接得到 data，不要再读 `res.data`。
3. **错误已提示**：拦截器会弹 `ElMessage`，页面只需处理 loading 与业务分支。
4. **管理端页面**必须带 `meta.admin`，并依赖后端 403 兜底。
5. **AI 流式接口**不要用 axios，保持原生 fetch + SSE 解析。
