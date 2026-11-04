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

## 服务规划

| 服务 | 端口 | 职责 |
|---|---|---|
| `yuedong-gateway` | 8080 | 网关、鉴权、路由 |
| `yuedong-user` | 8081 | 用户、登录、JWT |
| `yuedong-sport` | 8082 | 运动类型、运动记录、审核 |
| `yuedong-points` | 8083 | 积分、签到、赛季总榜 |
| `yuedong-product` | 8084 | 运动产品、优惠券、订单（第二期） |
| `yuedong-web` | 5173 | Vue 3 前端 |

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

- `yuedong_sport`
- `yuedong_points`
- `yuedong_product`

建表脚本：[docs/sql/yuedong-schema.sql](docs/sql/yuedong-schema.sql)

## 设计文档

- [需求分析与设计](docs/悦动-运动打卡与积分平台-需求分析与设计.md)
- [接口文档](docs/悦动-接口文档.md)
- [数据库设计](docs/悦动-数据库设计.md)

## 开发状态

- [x] 需求分析与总体设计
- [x] 接口文档
- [x] 数据库设计与 DDL
- [x] 本地 MySQL/Redis/Nacos/RabbitMQ 环境
- [ ] 后端微服务骨架
- [ ] 运动记录 + 积分 + 签到 + 总榜
- [ ] 管理端积分规则
- [ ] Vue 3 前端
- [ ] 本地联调

## Gitee

https://gitee.com/jiangnanxiaxiaoyu/yuedong.git
