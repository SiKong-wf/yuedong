/*
 * 职责：运动商品订单接口，提供下单、模拟支付、取消、我的订单分页与订单详情。
 * 所属层：controller（HTTP 入口）
 * 被谁调用：yuedong-web 前台页面经网关 /api/orders/** 调用
 * 依赖：OrderService；鉴权由网关 JwtAuthFilter 完成，本路径不在公开白名单内，必须携带 Bearer token
 */

package com.yuedong.product.controller;

import com.yuedong.common.domain.PageDTO;
import com.yuedong.common.domain.R;
import com.yuedong.product.domain.dto.OrderCreateDTO;
import com.yuedong.product.domain.dto.OrderQuery;
import com.yuedong.product.domain.vo.OrderVO;
import com.yuedong.product.service.OrderService;
import jakarta.validation.Valid;
import lombok.RequiredArgsConstructor;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

/**
 * 订单接口。
 *
 * <p>所有接口都以登录态中的 userId 为归属维度，Service 会校验订单归属，
 * 访问他人订单统一返回 NOT_FOUND，不泄露订单是否存在。</p>
 */
@RestController
@RequestMapping("/orders")
@RequiredArgsConstructor
public class OrderController {

    private final OrderService orderService;

    /**
     * 创建订单。
     *
     * <p>HTTP：POST /orders，需登录；入参带 requestId，同一用户重复提交相同 requestId
     * 会直接返回首次创建的订单（幂等）。库存不足或优惠券不可用时返回 CONFLICT。</p>
     *
     * @return 新建或幂等命中的订单，状态为 0 待支付
     */
    @PostMapping
    public R<OrderVO> create(@Valid @RequestBody OrderCreateDTO dto) {
        return R.ok(orderService.create(dto));
    }

    /**
     * 模拟支付：把待支付订单置为已支付。
     *
     * <p>HTTP：POST /orders/{orderId}/pay，需登录；不接第三方支付，直接改状态，
     * 已支付订单重复调用直接返回当前订单，非待支付状态抛 CONFLICT。</p>
     */
    @PostMapping("/{orderId}/pay")
    public R<OrderVO> pay(@PathVariable("orderId") Long orderId) {
        return R.ok(orderService.pay(orderId));
    }

    /**
     * 取消未支付订单。
     *
     * <p>HTTP：POST /orders/{orderId}/cancel，需登录；仅待支付订单可取消，
     * 取消后回补库存并退还优惠券；已取消的订单重复取消直接返回成功。</p>
     */
    @PostMapping("/{orderId}/cancel")
    public R<Void> cancel(@PathVariable("orderId") Long orderId) {
        orderService.cancel(orderId);
        return R.ok();
    }

    /**
     * 分页查询我的订单，按创建时间倒序。
     *
     * <p>HTTP：GET /orders/page，需登录；user_id 取自登录态，status 可选。</p>
     */
    @GetMapping("/page")
    public R<PageDTO<OrderVO>> page(OrderQuery query) {
        return R.ok(orderService.page(query));
    }

    /**
     * 查询订单详情。
     *
     * <p>HTTP：GET /orders/{orderId}，需登录；非本人订单返回 NOT_FOUND。</p>
     */
    @GetMapping("/{orderId}")
    public R<OrderVO> detail(@PathVariable("orderId") Long orderId) {
        return R.ok(orderService.detail(orderId));
    }
}
