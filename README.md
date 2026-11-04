# 悦动 · 运动打卡与积分平台

面向运动爱好者的运动打卡与积分平台：记录运动、获得积分、每日签到、赛季总榜、运动产品与优惠券。

## 技术栈（规划）

- Java 17 + Spring Boot 3.2
- Spring Cloud 2023 + Spring Cloud Alibaba 2023
- Nacos 注册中心
- OpenFeign
- RabbitMQ
- MyBatis-Plus + MySQL 8
- Redis
- Spring Security + JWT
- Vue 3 + Vite + Element Plus

## 服务

| 服务 | 端口 | 职责 |
|---|---|---|
| `yuedong-gateway` | 8080 | 网关、JWT 校验、角色校验、路由 |
| `yuedong-user` | 8081 | 用户、登录、注册、内部用户查询 |
| `yuedong-sport` | 8082 | 运动类型、积分规则、运动记录、审核 |
| `yuedong-points` | 8083 | 积分、签到、赛季总榜、榜单重建 |
| `yuedong-product` | 8084 | 运动产品、优惠券、订单、模拟支付 |
| `yuedong-web` | 5173 | Vue 3 + Element Plus 前端 |

## 本地中间件

统一目录：`D:\DevTools\middleware`

| 组件 | 地址 |
|---|---|
| Nacos | http://127.0.0.1:8848/nacos/ |
| RabbitMQ | 127.0.0.1:5672 |
| RabbitMQ 管理端 | http://127.0.0.1:15672/ |
| Redis | 127.0.0.1:6379 |
| MySQL | 127.0.0.1:3306 |

启动脚本：

```bat
D:\DevTools\middleware\start-all.bat
```

说明见 `D:\DevTools\middleware\README.md`。

## 数据库

数据库统一使用 `yuedong_` 前缀：

- `yuedong_user`
- `yuedong_sport`
- `yuedong_points`
- `yuedong_product`

建表脚本：[docs/sql/yuedong-schema.sql](docs/sql/yuedong-schema.sql)

## 设计文档

- [需求分析与设计](docs/悦动-运动打卡与积分平台-需求分析与设计.md)
- [微服务详细设计](docs/悦动-微服务详细设计.md)
- [接口文档](docs/悦动-接口文档.md)
- [数据库设计](docs/悦动-数据库设计.md)
- [前端设计](docs/悦动-前端设计.md)

## 启动

### 1. 中间件

```bat
D:\DevTools\middleware\start-all.bat
```

确保 Nacos 8848、RabbitMQ 5672、Redis 6379、MySQL 3306 正常。

### 2. 数据库

```bash
mysql --default-character-set=utf8mb4 -uroot -p < docs/sql/yuedong-schema.sql
mysql --default-character-set=utf8mb4 -uroot -p < docs/sql/fix-encoding.sql
mysql --default-character-set=utf8mb4 -uroot -p < docs/sql/phase2-seed.sql
```

### 3. 后端

先打包：

```bash
mvn -DskipTests package
```

按顺序启动：

```bash
java -jar yuedong-user/target/yuedong-user-1.0.0.jar
java -jar yuedong-sport/target/yuedong-sport-1.0.0.jar
java -jar yuedong-points/target/yuedong-points-1.0.0.jar
java -jar yuedong-product/target/yuedong-product-1.0.0.jar
java -jar yuedong-gateway/target/yuedong-gateway-1.0.0.jar
```

### 4. 前端

```bash
cd yuedong-web
npm install
npm run dev
```

访问 http://127.0.0.1:5173

也可以直接双击根目录 `start-services.bat` 启动四个后端服务和前端。

### 本地账号

- 管理员：`admin / admin123`
- 普通用户：`user / user123`

## 开发状态

- [x] 需求分析与总体设计
- [x] 微服务详细设计
- [x] 接口文档
- [x] 数据库设计与 DDL
- [x] 本地 MySQL/Redis/Nacos/RabbitMQ 环境
- [x] 微服务骨架：gateway/user/sport/points
- [x] 登录、JWT、USER/ADMIN 权限
- [x] 运动记录 + RabbitMQ 积分
- [x] 积分日上限 + 积分流水
- [x] 签到 + 总榜 + 个人排名
- [x] 管理端积分规则 + 记录审核
- [x] Vue 3 前端
- [x] 本地联调
- [x] 商品/优惠券/订单
- [x] 模拟支付
- [x] 商品和优惠券管理端

## Gitee

https://gitee.com/jiangnanxiaxiaoyu/yuedong.git
