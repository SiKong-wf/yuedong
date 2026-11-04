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

@RestController
@RequestMapping("/orders")
@RequiredArgsConstructor
public class OrderController {

    private final OrderService orderService;

    @PostMapping
    public R<OrderVO> create(@Valid @RequestBody OrderCreateDTO dto) {
        return R.ok(orderService.create(dto));
    }

    @PostMapping("/{orderId}/pay")
    public R<OrderVO> pay(@PathVariable("orderId") Long orderId) {
        return R.ok(orderService.pay(orderId));
    }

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
