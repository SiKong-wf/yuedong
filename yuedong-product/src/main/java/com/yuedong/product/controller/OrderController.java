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
 * 所有接口以登录态 userId 校验订单归属；访问他人订单统一返回 NOT_FOUND，不泄露订单是否存在。
 */
@RestController
@RequestMapping("/orders")
@RequiredArgsConstructor
public class OrderController {

    private final OrderService orderService;

    /** 创建订单；同用户重复提交相同 requestId 幂等返回首次订单，库存不足或券不可用时抛 CONFLICT。 */
    @PostMapping
    public R<OrderVO> create(@Valid @RequestBody OrderCreateDTO dto) {
        return R.ok(orderService.create(dto));
    }

    /** 模拟支付，将待支付订单置为已支付；已支付订单重复调用幂等返回，非待支付抛 CONFLICT。 */
    @PostMapping("/{orderId}/pay")
    public R<OrderVO> pay(@PathVariable("orderId") Long orderId) {
        return R.ok(orderService.pay(orderId));
    }

    /** 取消待支付订单，回补库存并退还优惠券；已取消订单重复调用幂等返回成功。 */
    @PostMapping("/{orderId}/cancel")
    public R<Void> cancel(@PathVariable("orderId") Long orderId) {
        orderService.cancel(orderId);
        return R.ok();
    }

    @GetMapping("/page")
    public R<PageDTO<OrderVO>> page(OrderQuery query) {
        return R.ok(orderService.page(query));
    }

    @GetMapping("/{orderId}")
    public R<OrderVO> detail(@PathVariable("orderId") Long orderId) {
        return R.ok(orderService.detail(orderId));
    }
}
